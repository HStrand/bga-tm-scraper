#!/usr/bin/env python3
"""
Scrape every Terraforming Mars game of one BGA player, end to end.

One run does, in order:
  1. Reads the player's game history on BGA.
  2. Registers ("indexes") each game in the registry, unless its log is already stored there.
  3. Adds the player to the registry's Players table if they are not in it.
  4. Scrapes the replays, newest game first, and uploads the parsed logs.

BGA allows about 200 replay views per account per day. When the limit is hit the script stops;
run the same command again later and it continues where it left off. Progress is kept in
data/player_replays/<player_id>.json, and a game whose log is already in the registry is never
scraped again, so the script is safe to re-run at any time (it also picks up new games).

Uses config.py for the BGA login, Chrome paths and the registry key, like scrape_replays.py.

Usage:
    python scrape_player_replays.py <player_id>
    python scrape_player_replays.py <player_id> --limit 50       # at most 50 replays this run
    python scrape_player_replays.py <player_id> --index-only     # steps 1-3, no replay views spent
    python scrape_player_replays.py <player_id> --retry-failed   # include games that failed before
"""

import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

import requests

import config
from bga_tm_scraper.scraper import TMScraper
from bga_tm_scraper.parser import Parser
from bga_tm_scraper.diagnostics import setup_logging
from gui.api_client import APIClient
from gui.version import BUILD_VERSION
from scrape_replays import configure_logging, scraping_loop

STATE_DIR = "data/player_replays"
DEFAULT_API_BASE_URL = "https://bga-tm-scraper-functions.azurewebsites.net/api"
MAX_INDEX_ATTEMPTS = 3          # table-page failures before a game is set aside
MAX_CONSECUTIVE_FAILURES = 3    # failures in a row before the run stops
BROWSER_RECYCLE_EVERY = 200     # pages between browser restarts (Chrome leaks memory)

# Game statuses in the state file.
FOUND = "found"                 # seen in the game history, nothing done yet
INDEXED = "indexed"             # registered in the registry, replay not scraped
UPLOADED = "uploaded"           # scraped and stored by this script
STORED = "stored"               # the registry already had the game's log
DELETED = "deleted"             # BGA no longer has the replay
FAILED = "failed"               # replay scrape, parse or upload failed
UNINDEXABLE = "unindexable"     # the table page could not be read or the game cannot be registered

logger = logging.getLogger("scrape_player_replays")


class State:
    """Progress for one player, saved after every game."""

    def __init__(self, player_id: str):
        self.path = os.path.join(STATE_DIR, f"{player_id}.json")
        self.data: Dict[str, Any] = {
            "player_id": player_id,
            "history_complete": False,
            "player_registered": False,
            "games": {},
        }
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                self.data.update(json.load(f))

    @property
    def games(self) -> Dict[str, Dict[str, Any]]:
        return self.data["games"]

    def with_status(self, *statuses: str) -> List[str]:
        """Table ids with one of the statuses, newest game first."""
        ids = [tid for tid, game in self.games.items() if game.get("status") in statuses]
        return sorted(ids, key=int, reverse=True)

    def set(self, table_id: str, status: str, detail: str = "") -> None:
        game = self.games[table_id]
        game["status"] = status
        game["detail"] = detail
        game["at"] = datetime.now().isoformat(timespec="seconds")
        self.save()

    def save(self) -> None:
        os.makedirs(STATE_DIR, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def summary(self) -> str:
        counts: Dict[str, int] = {}
        for game in self.games.values():
            counts[game.get("status", "?")] = counts.get(game.get("status", "?"), 0) + 1
        return ", ".join(f"{status} {n}" for status, n in sorted(counts.items())) or "no games"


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

    def before_page(self) -> bool:
        """Recycle the browser when due. False when it could not be restarted."""
        if self.pages >= BROWSER_RECYCLE_EVERY:
            print(f"Restarting the browser after {self.pages} pages...")
            if not self.scraper.restart_browser():
                return False
            self.pages = 0
        self.pages += 1
        return True

    def after_page(self, ok: bool) -> bool:
        """Count the outcome. False when the run should stop."""
        if ok:
            self.consecutive_failures = 0
            return True
        self.consecutive_failures += 1
        if self.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            print(f"{MAX_CONSECUTIVE_FAILURES} games failed in a row, stopping. See debug/client.log.")
            return False
        if not self.scraper.is_driver_alive():
            print("The browser session died, restarting it...")
            if not self.scraper.restart_browser():
                print("Browser restart failed, stopping.")
                return False
            self.pages = 0
        return True


def update_history(browser: Browser, state: State, player_id: str) -> bool:
    """Step 1: add the games in the player's BGA history to the state."""
    print("\n== Step 1: game history ==")
    # After a complete first read, stop at the first page of games already known.
    known = set(state.games) if state.data["history_complete"] and state.games else None
    found = browser.scraper.scrape_player_game_history(player_id, max_clicks=1000, known_game_ids=known)
    if not found and not state.games:
        print(f"No games found for player {player_id}. Check the player ID.")
        return False

    new = 0
    for game in found:
        table_id = str(game["table_id"])
        if table_id not in state.games:
            state.games[table_id] = {
                "status": FOUND,
                "raw_datetime": game.get("raw_datetime"),
                "parsed_datetime": game.get("parsed_datetime"),
            }
            new += 1
    state.data["history_complete"] = True
    state.save()
    print(f"{new} new games, {len(state.games)} in total.")
    return True


def build_meta(table_id: str, player_id: str, game: Dict[str, Any], result: Dict[str, Any],
               players: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The game in the shape of a registry assignment, which is what the replay loop takes."""
    return {
        "tableId": table_id,
        "playerPerspective": player_id,
        "versionId": result.get("version"),
        "gameMode": result.get("game_mode", "Normal mode"),
        "map": result.get("map"),
        "preludeOn": result.get("prelude_on"),
        "coloniesOn": result.get("colonies_on"),
        "corporateEraOn": result.get("corporate_era_on"),
        "draftOn": result.get("draft_on"),
        "beginnersCorporationsOn": result.get("beginners_corporations_on"),
        "gameSpeed": result.get("game_speed"),
        "playedAt": game.get("parsed_datetime"),
        "players": [
            {
                "playerId": p["player_id"],
                "playerName": p["player_name"],
                "position": p["position"],
                "arenaPoints": p["arena_points"],
                "arenaPointsChange": p["arena_points_change"],
                "elo": p["game_rank"],
                "eloChange": p["game_rank_change"] or 0,
            }
            for p in players
        ],
    }


def index_one(browser: Browser, api: APIClient, state: State, player_id: str, table_id: str,
              registered: set) -> bool:
    """Read one table page and register the game. Returns False when the page or upload failed."""
    game = state.games[table_id]

    def failed(detail: str) -> bool:
        game["index_attempts"] = game.get("index_attempts", 0) + 1
        give_up = game["index_attempts"] >= MAX_INDEX_ATTEMPTS
        state.set(table_id, UNINDEXABLE if give_up else FOUND, detail)
        return False

    result = browser.scraper.scrape_table_only(table_id, player_id, save_raw=False, raw_data_dir=None)
    if not result or not result.get("success"):
        return failed("the table page could not be read")
    if not result.get("version"):
        return failed("no version id on the game review page")

    if not game.get("parsed_datetime"):
        date_info = result.get("game_date_info") or {}
        game["raw_datetime"] = date_info.get("raw_datetime", "unknown")
        game["parsed_datetime"] = date_info.get("parsed_datetime")

    # The registry keeps only players with a finishing position; a game without any is not stored.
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
    ranked = [p for p in players if p["player_id"] and p["player_name"] and p["position"] is not None]
    if not ranked:
        state.set(table_id, UNINDEXABLE, "no ranked players (solo or abandoned game)")
        return True

    if table_id not in registered:
        uploaded = api.update_single_game({
            "table_id": table_id,
            "raw_datetime": game.get("raw_datetime") or "unknown",
            "parsed_datetime": game.get("parsed_datetime"),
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
            return failed(f"the registry did not accept the game: {why.get('detail', 'no detail')}")

    game["meta"] = build_meta(table_id, player_id, game, result, ranked)
    state.set(table_id, INDEXED)
    return True


def index_games(browser: Browser, api: APIClient, state: State, player_id: str, retry_failed: bool) -> bool:
    """Step 2: register every game that is not in the registry yet. False when the run should stop."""
    print("\n== Step 2: registering games ==")
    statuses = (FOUND, UNINDEXABLE) if retry_failed else (FOUND,)
    todo = state.with_status(*statuses)
    if not todo:
        print("Nothing to register.")
        return True

    registered = set(api.get_indexed_games_by_player(player_id))
    print(f"{len(todo)} games to look at; {len(registered)} already registered for this player.")

    for i, table_id in enumerate(todo, 1):
        if log_is_stored(api, table_id):
            state.set(table_id, STORED, "the registry already has this game")
            print(f"[{i}/{len(todo)}] {table_id}: already in the registry")
            continue

        if not browser.before_page():
            print("Browser restart failed, stopping.")
            return False
        try:
            ok = index_one(browser, api, state, player_id, table_id, registered)
        except Exception as e:  # one bad game must not end the run
            logger.exception(f"Indexing game {table_id} failed")
            state.set(table_id, FOUND, f"{type(e).__name__}: {e}")
            ok = False
        game = state.games[table_id]
        print(f"[{i}/{len(todo)}] {table_id}: {game['status']} {game.get('detail', '')}".rstrip(), flush=True)

        if not browser.after_page(ok):
            return False
        if config.REQUEST_DELAY > 0:
            time.sleep(config.REQUEST_DELAY)
    return True


def ensure_player_registered(api: APIClient, state: State, player_id: str) -> None:
    """Step 3: add the player to the Players table, only if the registry says they are not in it."""
    print("\n== Step 3: player registration ==")
    if state.data["player_registered"]:
        print("Already registered.")
        return

    info = api.get_player(player_id)
    if info is None:
        print("The registry could not say whether the player is registered; left as it is.")
        print("(This does not affect scraping. It is checked again on the next run.)")
        return
    if info.get("exists"):
        state.data["player_registered"] = True
        state.save()
        print(f"Already registered as {info.get('name')}.")
        return

    # Name and Elo come from the player's most recent game that was read here.
    me = None
    for table_id in sorted(state.games, key=int, reverse=True):
        for player in (state.games[table_id].get("meta") or {}).get("players", []):
            if str(player.get("playerId")) == str(player_id):
                me = player
                break
        if me:
            break
    if not me:
        print("No game read yet that names the player; registration is tried again on the next run.")
        return

    ok = api.update_players([{
        "playerId": int(player_id),
        "name": me["playerName"],
        "country": "Unknown",
        "elo": int(me.get("elo") or 0),
        "updatedAt": str(datetime.utcnow()),
    }])
    if ok:
        state.data["player_registered"] = True
        state.save()
        print(f"Registered {me['playerName']} (Elo {me.get('elo')}).")
    else:
        print("Registering the player failed; it is tried again on the next run.")


def scrape_games(browser: Browser, api: APIClient, state: State, retry_failed: bool,
                 limit: Optional[int]) -> None:
    """Step 4: scrape and upload the replays of the registered games."""
    print("\n== Step 4: scraping replays ==")
    statuses = (INDEXED, FAILED) if retry_failed else (INDEXED,)
    todo = state.with_status(*statuses)
    if not todo:
        print("Nothing to scrape.")
        return
    print(f"{len(todo)} games to scrape" + (f", at most {limit} this run." if limit else "."))

    parser = Parser()
    delay = getattr(config, "REQUEST_DELAY", 0.0)
    replays = 0

    for i, table_id in enumerate(todo, 1):
        if limit and replays >= limit:
            print(f"Reached this run's limit of {limit} replays.")
            break

        # Someone else may have stored the game since it was registered: do not spend a view on it.
        stored = log_is_stored(api, table_id)
        if stored is None:
            print("The registry is not answering, stopping. Run the command again later.")
            break
        if stored:
            state.set(table_id, STORED, "the registry already has this game")
            print(f"[{i}/{len(todo)}] {table_id}: already in the registry")
            continue

        if not browser.before_page():
            print("Browser restart failed, stopping.")
            break
        result = scraping_loop(
            api=api, scraper=browser.scraper, parser=parser,
            games=[state.games[table_id]["meta"]],
            per_game_delay=delay, email=config.BGA_EMAIL, logger=logger,
        )
        if result["limit_reached"]:
            print("BGA's daily replay limit is reached. Run the same command again tomorrow to continue.")
            break

        replays += 1
        if result["successes"]:
            state.set(table_id, UPLOADED)
        elif result["failures"]:
            state.set(table_id, FAILED, "see debug/failures.jsonl")
        else:
            state.set(table_id, DELETED, "BGA no longer has this replay")
        print(f"[{i}/{len(todo)}] {table_id}: {state.games[table_id]['status']}", flush=True)

        if not browser.after_page(not result["failures"]):
            break


def main() -> None:
    arg_parser = argparse.ArgumentParser(
        description="Register and scrape every Terraforming Mars game of one BGA player. Safe to re-run.")
    arg_parser.add_argument("player_id", help="BGA player ID (the number in the player's profile address)")
    arg_parser.add_argument("--limit", type=int, default=None, help="Scrape at most this many replays this run")
    arg_parser.add_argument("--index-only", action="store_true",
                            help="Register the games and the player, scrape no replays")
    arg_parser.add_argument("--retry-failed", action="store_true",
                            help="Also retry games that failed in an earlier run")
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

    state = State(args.player_id)
    print(f"Player {args.player_id}. Version {BUILD_VERSION}. Progress file: {state.path}")
    if state.games:
        print(f"Resuming: {state.summary()}")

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
        if update_history(browser, state, args.player_id):
            keep_going = index_games(browser, api, state, args.player_id, args.retry_failed)
            ensure_player_registered(api, state, args.player_id)
            if keep_going and not args.index_only:
                scrape_games(browser, api, state, args.retry_failed, args.limit)
    finally:
        try:
            scraper.close_browser()
        except Exception:
            pass
        print(f"\nPlayer {args.player_id}: {state.summary()}")
        left = len(state.with_status(FOUND, INDEXED))
        if left:
            print(f"{left} games still to do. Run the same command again to continue.")
        elif state.games:
            print("Nothing left to do. Run the command again any time to pick up new games.")
        set_aside = len(state.with_status(FAILED, UNINDEXABLE))
        if set_aside:
            print(f"{set_aside} games were set aside after failing; add --retry-failed to try them again.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nInterrupted. Progress is saved; run the same command again to continue.")
        sys.exit(130)
