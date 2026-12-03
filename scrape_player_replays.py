#!/usr/bin/env python3
"""
Scrape every Terraforming Mars game of one BGA player, end to end.

One run does, in order:
  1. Reads the player's game history on BGA.
  2. Registers ("indexes") each game the registry does not know yet.
  3. Adds the player to the registry's Players table if they are not in it.
  4. Asks the registry which of the player's games still lack a replay, scrapes those
     newest game first, and uploads the parsed logs.

BGA allows about 200 replay views per account per day. When the limit is hit the script stops;
run the same command again later and it continues. Nothing is kept locally: the registry is the
record of what is done, so the script can be re-run at any time and from any machine, and it
picks up new games. A game that fails is tried again on the next run.

Uses config.py for the BGA login, Chrome paths and the registry key, like scrape_replays.py.

Usage:
    python scrape_player_replays.py <player_id>
    python scrape_player_replays.py <player_id> --limit 50       # at most 50 replays this run
    python scrape_player_replays.py <player_id> --index-only     # steps 1-3, no replay views spent
"""

import argparse
import logging
import sys
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import requests

import config
from bga_tm_scraper.scraper import TMScraper
from bga_tm_scraper.parser import Parser
from bga_tm_scraper.diagnostics import setup_logging
from gui.api_client import APIClient
from gui.version import BUILD_VERSION
from scrape_replays import configure_logging, scraping_loop

DEFAULT_API_BASE_URL = "https://bga-tm-scraper-functions.azurewebsites.net/api"
MAX_CONSECUTIVE_FAILURES = 3    # failures in a row before the run stops
BROWSER_RECYCLE_EVERY = 200     # pages between browser restarts (Chrome leaks memory)

logger = logging.getLogger("scrape_player_replays")


class Stop(Exception):
    """The run cannot go on; the message says why."""


def log_is_stored(api: APIClient, table_id: str) -> Optional[bool]:
    """Whether the registry holds a game log for the table (under any player). None: no answer."""
    try:
        response = requests.get(f"{api.base_url}/game-log/{table_id}", stream=True, timeout=api.timeout)
        response.close()
    except requests.exceptions.RequestException:
        return None
    if response.status_code == 200:
        return True
    if response.status_code == 404:
        return False
    return None


class Browser:
    """The scraper plus the housekeeping shared by the indexing and scraping loops."""

    def __init__(self, scraper: TMScraper):
        self.scraper = scraper
        self.pages = 0
        self.consecutive_failures = 0

    def before_page(self) -> None:
        """Recycle the browser when due."""
        if self.pages >= BROWSER_RECYCLE_EVERY:
            print(f"Restarting the browser after {self.pages} pages...")
            if not self.scraper.restart_browser():
                raise Stop("The browser could not be restarted.")
            self.pages = 0
        self.pages += 1

    def after_page(self, ok: bool) -> None:
        """Count the outcome; stop the run after repeated failures."""
        if ok:
            self.consecutive_failures = 0
            return
        self.consecutive_failures += 1
        if self.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            raise Stop(f"{MAX_CONSECUTIVE_FAILURES} games failed in a row. See debug/client.log.")
        if not self.scraper.is_driver_alive():
            print("The browser session died, restarting it...")
            if not self.scraper.restart_browser():
                raise Stop("The browser could not be restarted.")
            self.pages = 0


def read_history(browser: Browser, player_id: str) -> List[Dict[str, Any]]:
    """Step 1: every finished game in the player's BGA history, newest first."""
    print("\n== Step 1: game history ==")
    found = browser.scraper.scrape_player_game_history(player_id, max_clicks=1000)
    if not found:
        raise Stop(f"No games found for player {player_id}. Check the player ID.")
    games = {str(game["table_id"]): game for game in found}
    print(f"{len(games)} games in the history.")
    return [games[table_id] for table_id in sorted(games, key=int, reverse=True)]


def index_one(browser: Browser, api: APIClient, player_id: str, game: Dict[str, Any]) -> Tuple[bool, str]:
    """Read one table page and register the game. Returns (page and upload worked, outcome)."""
    table_id = str(game["table_id"])
    result = browser.scraper.scrape_table_only(table_id, player_id, save_raw=False, raw_data_dir=None)
    if not result or not result.get("success"):
        return False, "the table page could not be read"
    if not result.get("version"):
        return False, "no version id on the game review page"

    raw_datetime, parsed_datetime = game.get("raw_datetime"), game.get("parsed_datetime")
    if not parsed_datetime:
        date_info = result.get("game_date_info") or {}
        raw_datetime = date_info.get("raw_datetime", "unknown")
        parsed_datetime = date_info.get("parsed_datetime")

    players = [
        {
            "player_name": elo.player_name or name,
            "player_id": elo.player_id,
            "position": elo.position,
            "arena_points": elo.arena_points,
            "arena_points_change": elo.arena_points_change,
            "game_rank": elo.game_rank,
            "game_rank_change": elo.game_rank_change,
        }
        for name, elo in (result.get("elo_data") or {}).items()
    ]
    # The registry keeps only players with a finishing position; a game without any is not stored.
    if not any(p["player_id"] and p["player_name"] and p["position"] is not None for p in players):
        return True, "skipped: no ranked players (solo or abandoned game)"

    uploaded = api.update_single_game({
        "table_id": table_id,
        "raw_datetime": raw_datetime or "unknown",
        "parsed_datetime": parsed_datetime,
        "game_mode": result.get("game_mode", "Normal mode"),
        "version": result.get("version"),
        "player_perspective": player_id,
        "scraped_at": result.get("scraped_at"),
        "players": players,
        "map": result.get("map"),
        "prelude_on": result.get("prelude_on"),
        "colonies_on": result.get("colonies_on"),
        "corporate_era_on": result.get("corporate_era_on"),
        "draft_on": result.get("draft_on"),
        "beginners_corporations_on": result.get("beginners_corporations_on"),
        "game_speed": result.get("game_speed"),
    }, indexed_by_email=config.BGA_EMAIL)
    if not uploaded:
        why = getattr(api, "last_error", None) or {}
        return False, f"the registry did not accept the game: {why.get('detail', 'no detail')}"
    return True, "registered"


def index_games(browser: Browser, api: APIClient, player_id: str, history: List[Dict[str, Any]]) -> None:
    """Step 2: register every game in the history that the registry does not know yet."""
    print("\n== Step 2: registering games ==")
    registered = set(api.get_indexed_games_by_player(player_id))
    if api.last_error:
        raise Stop("The registry did not answer which games are registered. Run the command again later.")
    todo = [game for game in history if str(game["table_id"]) not in registered]
    print(f"{len(registered)} games already registered for this player, {len(todo)} to look at.")

    counts: Dict[str, int] = {}
    for i, game in enumerate(todo, 1):
        table_id = str(game["table_id"])
        # A log stored under another player's perspective covers the game: no second entry for it.
        if log_is_stored(api, table_id):
            counts["already stored"] = counts.get("already stored", 0) + 1
            print(f"[{i}/{len(todo)}] {table_id}: already in the registry")
            continue

        browser.before_page()
        try:
            ok, outcome = index_one(browser, api, player_id, game)
        except Exception as e:  # one bad game must not end the run
            logger.exception(f"Indexing game {table_id} failed")
            ok, outcome = False, f"{type(e).__name__}: {e}"
        key = outcome.split(":")[0] if ok else "failed"
        counts[key] = counts.get(key, 0) + 1
        print(f"[{i}/{len(todo)}] {table_id}: {outcome}", flush=True)

        browser.after_page(ok)
        if config.REQUEST_DELAY > 0:
            time.sleep(config.REQUEST_DELAY)

    if counts:
        print("Registering: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))


def ensure_player_registered(api: APIClient, player_id: str, unscraped: Optional[List[Dict[str, Any]]]) -> None:
    """Step 3: add the player to the Players table, only if the registry says they are not in it."""
    print("\n== Step 3: player registration ==")
    info = api.get_player(player_id)
    if info is None:
        print("The registry could not say whether the player is registered; left as it is.")
        return
    if info.get("exists"):
        print(f"Already registered as {info.get('name')}.")
        return

    # Name and Elo come from the player's most recent game that still needs a replay.
    me = None
    for game in unscraped or []:
        me = next((p for p in game.get("players") or [] if str(p.get("playerId")) == str(player_id)), None)
        if me:
            break
    if not me:
        print("No registered game names the player, so there is nothing to register them from.")
        return

    ok = api.update_players([{
        "playerId": int(player_id),
        "name": me["playerName"],
        "country": "Unknown",
        "elo": int(me.get("elo") or 0),
        "updatedAt": str(datetime.utcnow()),
    }])
    print(f"Registered {me['playerName']} (Elo {me.get('elo')})." if ok else "Registering the player failed.")


def scrape_games(browser: Browser, api: APIClient, games: List[Dict[str, Any]], limit: Optional[int]) -> int:
    """Step 4: scrape and upload the replays. Returns how many games are left for a later run."""
    print("\n== Step 4: scraping replays ==")
    if not games:
        print("Nothing to scrape.")
        return 0
    print(f"{len(games)} games to scrape" + (f", at most {limit} this run." if limit else "."))

    parser = Parser()
    delay = getattr(config, "REQUEST_DELAY", 0.0)
    counts = {"uploaded": 0, "already stored": 0, "replay deleted": 0, "failed": 0}
    replays = 0

    try:
        for i, game in enumerate(games, 1):
            table_id = str(game["tableId"])
            if limit and replays >= limit:
                print(f"Reached this run's limit of {limit} replays.")
                break

            # Someone else may have stored the game in the meantime: do not spend a view on it.
            stored = log_is_stored(api, table_id)
            if stored is None:
                raise Stop("The registry is not answering. Run the command again later.")
            if stored:
                counts["already stored"] += 1
                print(f"[{i}/{len(games)}] {table_id}: already in the registry")
                continue

            browser.before_page()
            result = scraping_loop(
                api=api, scraper=browser.scraper, parser=parser, games=[game],
                per_game_delay=delay, email=config.BGA_EMAIL, logger=logger,
            )
            if result["limit_reached"]:
                print("BGA's daily replay limit is reached. Run the same command again tomorrow to continue.")
                break

            replays += 1
            outcome = "uploaded" if result["successes"] else "failed" if result["failures"] else "replay deleted"
            counts[outcome] += 1
            detail = " (see debug/failures.jsonl; tried again on the next run)" if outcome == "failed" else ""
            print(f"[{i}/{len(games)}] {table_id}: {outcome}{detail}", flush=True)
            browser.after_page(outcome != "failed")
    finally:
        print("Scraping: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    return len(games) - counts["uploaded"] - counts["already stored"] - counts["replay deleted"]


def main() -> None:
    arg_parser = argparse.ArgumentParser(
        description="Register and scrape every Terraforming Mars game of one BGA player. Safe to re-run.")
    arg_parser.add_argument("player_id", help="BGA player ID (the number in the player's profile address)")
    arg_parser.add_argument("--limit", type=int, default=None, help="Scrape at most this many replays this run")
    arg_parser.add_argument("--index-only", action="store_true",
                            help="Register the games and the player, scrape no replays")
    args = arg_parser.parse_args()

    if not args.player_id.isdigit():
        arg_parser.error("player_id must be a number")

    configure_logging()
    setup_logging("scrape_player_replays")

    missing = [key for key in ("API_KEY", "BGA_EMAIL", "BGA_PASSWORD") if not getattr(config, key, None)]
    if missing:
        print("ERROR: Missing required values in config.py: " + ", ".join(missing))
        sys.exit(1)

    api = APIClient(
        api_key=config.API_KEY,
        base_url=getattr(config, "API_BASE_URL", DEFAULT_API_BASE_URL),
        version=BUILD_VERSION,
    )
    api.timeout = getattr(config, "TIMEOUT", 60)
    print(f"Player {args.player_id}. Version {BUILD_VERSION}.")

    # Asked before the browser starts: without this answer the run cannot know what is left to do.
    if api.get_unscraped_games_by_player(args.player_id) is None:
        print("The registry did not answer which games are left (GetUnscrapedGamesByPlayer). "
              "It may be unreachable, or not yet updated for this script.")
        sys.exit(1)

    scraper = TMScraper(
        chromedriver_path=getattr(config, "CHROMEDRIVER_PATH", None),
        chrome_path=getattr(config, "CHROME_PATH", None),
        request_delay=getattr(config, "REQUEST_DELAY", 0.0),
        headless=True,
        email=config.BGA_EMAIL,
        password=config.BGA_PASSWORD,
    )
    if hasattr(config, "CURRENT_SPEED"):
        scraper.speed_settings = config.CURRENT_SPEED
        scraper.speed_profile = getattr(config, "SPEED_PROFILE", "NORMAL")
    if not scraper.start_browser_and_login():
        print("Authentication failed. Check the BGA credentials and Chrome settings in config.py.")
        sys.exit(1)

    browser = Browser(scraper)
    try:
        history = read_history(browser, args.player_id)
        index_games(browser, api, args.player_id, history)

        unscraped = api.get_unscraped_games_by_player(args.player_id)
        ensure_player_registered(api, args.player_id, unscraped)
        if unscraped is None:
            raise Stop("The registry did not answer which games are left. Run the command again later.")

        if args.index_only:
            print(f"\n{len(unscraped)} games are registered and waiting for a replay scrape.")
        else:
            left = scrape_games(browser, api, unscraped, args.limit)
            print(f"\n{left} games still to do. Run the same command again to continue." if left
                  else "\nNothing left to do. Run the command again any time to pick up new games.")
    except Stop as stop:
        print(f"\nStopped: {stop}")
        sys.exit(1)
    finally:
        try:
            scraper.close_browser()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nInterrupted. Run the same command again to continue.")
        sys.exit(130)
