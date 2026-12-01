#!/usr/bin/env python3
"""
Simple CLI script to perform replay scraping assignments.

- Requests a new 'replayscraping' assignment (default 200 games; configurable with --count).
- Uses config.py for BGA credentials, Chrome/Chromedriver paths, API key, and request delay.
- Starts a headless Chrome session, logs into BGA, scrapes replay pages using assignment metadata,
  parses them into structured data, and uploads via the API's StoreGameLog endpoint.
- Stops immediately if the daily replay limit is reached.

Intended for automation (e.g., daily scheduler/cron/Task Scheduler).
"""

import argparse
import logging
import sys
import time
from typing import Any, Dict, Optional

# Try to import local config; fall back to example with a clear message if missing
try:
    import config  # type: ignore
except ImportError as e:
    print("ERROR: config.py not found. Copy config.example.py to config.py and fill in your values.")
    sys.exit(1)

from gui.api_client import APIClient

from bga_tm_scraper.scraper import TMScraper
from bga_tm_scraper.parser import Parser
from bga_tm_scraper.diagnostics import record_failure, setup_logging

# Optional version string as used by GUI; if missing, proceed without it
try:
    from gui.version import BUILD_VERSION as GUI_BUILD_VERSION
except Exception:
    GUI_BUILD_VERSION = None


def build_assignment_metadata(game: Dict[str, Any]) -> Dict[str, Any]:
    """
    Build the assignment metadata structure expected by Parser.convert_assignment_to_game_metadata
    from a single 'game' entry in the assignment.
    """
    return {
        "gameMode": game.get("gameMode", "Arena mode"),
        "versionId": game.get("versionId", ""),
        "players": game.get("players", []),  # array of { playerId, playerName, position, arenaPoints, arenaPointsChange, elo, eloChange }
        "map": game.get("map"),
        "preludeOn": game.get("preludeOn"),
        "coloniesOn": game.get("coloniesOn"),
        "corporateEraOn": game.get("corporateEraOn"),
        "draftOn": game.get("draftOn"),
        "beginnersCorporationsOn": game.get("beginnersCorporationsOn"),
        "gameSpeed": game.get("gameSpeed"),
        "playedAt": game.get("playedAt"),
    }


def request_assignment(api: APIClient, email: str, count: int) -> Optional[Dict[str, Any]]:
    """
    Request a new assignment from the API.
    """
    return api.get_next_assignment(email, count)


def configure_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("selenium").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Replay scraping CLI for BGA Terraforming Mars."
    )
    parser.add_argument(
        "-n",
        "--count",
        type=int,
        default=200,
        help="Number of games to request (max 200). Default: 200",
    )
    return parser.parse_args()


def scraping_loop(api, scraper, parser, games, per_game_delay, email, logger,
                  config_manager=None, assignment_id=None):
    """
    Process a list of replay scraping assignments.

    If ``config_manager`` and ``assignment_id`` are supplied, per-game
    progress is persisted via the assignment-progress helpers, and any
    games already recorded as completed/failed/skipped for this
    assignment are skipped on entry.

    Returns dict with keys: processed, successes, failures, limit_reached.
    """
    successes = 0
    failures = 0
    processed = 0
    limit_reached = False

    persist = config_manager is not None and assignment_id is not None
    already_processed: set = set()
    if persist:
        existing = config_manager.load_assignment_progress(assignment_id) or {}
        already_processed = (
            set(existing.get("completed_games", []))
            | set(existing.get("failed_games", []))
            | set(existing.get("skipped_games", []))
        )
        if already_processed:
            logger.info(
                f"Resuming assignment {assignment_id}: skipping "
                f"{len(already_processed)} already-processed game(s)"
            )

    for idx, game in enumerate(games, start=1):
        table_id = str(game.get("tableId", ""))
        version_id = str(game.get("versionId", ""))
        player_perspective = str(game.get("playerPerspective", ""))

        if not (table_id and version_id and player_perspective):
            logger.warning(
                f"Skipping game #{idx}: missing tableId/versionId/playerPerspective"
            )
            failures += 1
            continue

        if persist and table_id in already_processed:
            continue

        logger.info(f"[{idx}/{len(games)}] Processing game {table_id} (version {version_id}) ...")

        assignment_meta = build_assignment_metadata(game)

        def note_failure(stage, reason, detail="", exc=None, page_html=None):
            """Write the failed game to debug/failures.jsonl and the reason to the run log."""
            why = record_failure(
                table_id, stage, reason, detail, exc=exc, page_html=page_html,
                source="headless",
                player_perspective=player_perspective,
                version_id=version_id,
                game_mode=game.get("gameMode"),
                map=game.get("map"),
                colonies_on=game.get("coloniesOn"),
                player_count=len(game.get("players") or []),
                played_at=game.get("playedAt"),
            )
            logger.error(f"  Game {table_id} failed ({why})")

        try:
            replay_result = scraper.scrape_replay_only_with_metadata(
                table_id=table_id,
                version_id=version_id,
                player_perspective=player_perspective,
                save_raw=False,
                raw_data_dir=None,
            )
        except Exception as e:
            note_failure("scrape", "client_error", f"{type(e).__name__}: {e}", exc=e)
            failures += 1
            processed += 1
            if persist:
                config_manager.update_game_completion(assignment_id, table_id, False)
            if per_game_delay and per_game_delay > 0:
                time.sleep(per_game_delay)
            continue

        # Daily limit detection
        if replay_result and (
            replay_result.get("daily_limit_reached")
            or replay_result.get("limit_reached")
            or replay_result.get("error") == "replay_limit_reached"
        ):
            logger.info("Daily replay limit reached - stopping.")
            limit_reached = True
            break

        if replay_result and (replay_result.get("replay_deleted") or replay_result.get("error") == "replay_deleted"):
            logger.warning(f"Replay permanently deleted for table {table_id}")
            try:
                api.report_game_deleted(table_id, player_perspective)
            except Exception as e:
                logger.error(f"Failed to report deleted game {table_id}: {e}")
            processed += 1
            if persist:
                config_manager.update_game_skipped(assignment_id, table_id)
            if per_game_delay and per_game_delay > 0:
                time.sleep(per_game_delay)
            continue

        if not replay_result:
            why = dict(getattr(scraper, "last_failure", None) or {})
            note_failure("scrape", why.get("reason", "no_result"),
                         why.get("detail", "the scraper returned nothing"),
                         exc=why.get("exc"), page_html=why.get("page_html"))
            failures += 1
            processed += 1
            if persist:
                config_manager.update_game_completion(assignment_id, table_id, False)
            if per_game_delay and per_game_delay > 0:
                time.sleep(per_game_delay)
            continue

        if "html_content" in replay_result:
            try:
                gm = parser.convert_assignment_to_game_metadata(assignment_meta)
                game_obj = parser.parse_complete_game(
                    replay_html=replay_result["html_content"],
                    game_metadata=gm,
                    table_id=table_id,
                    player_perspective=player_perspective,
                )
                payload = parser._convert_game_data_to_api_format(game_obj, table_id, player_perspective)
                # A page that never loaded still "parses", into a game without moves, which the
                # registry rejects. Fail here, with the page kept, instead of uploading it.
                if not payload.get("moves"):
                    raise ValueError("no moves found in the replay page")
            except Exception as e:
                # A page without the replay's log data is a scrape problem, not a parser bug.
                html = replay_result["html_content"] or ""
                has_content = ("g_gamelogs" in html) or ("replaylogs_move" in html)
                note_failure("parse" if has_content else "scrape",
                             "parse_error" if has_content else "no_replay_content",
                             f"{type(e).__name__}: {e}", exc=e, page_html=html)
                failures += 1
                processed += 1
                if persist:
                    config_manager.update_game_completion(assignment_id, table_id, False)
                if per_game_delay and per_game_delay > 0:
                    time.sleep(per_game_delay)
                continue
        else:
            payload = replay_result

        upload_ok = False
        try:
            if api.store_game_log(payload, scraped_by_email=email):
                successes += 1
                upload_ok = True
                logger.info(f"  Uploaded logs for game {table_id}")
                if "html_content" in replay_result:
                    api.store_replay_html(table_id, player_perspective, replay_result["html_content"], scraped_by_email=email)
            else:
                failures += 1
                why = getattr(api, "last_error", None) or {}
                note_failure("upload", why.get("reason", "rejected"),
                             why.get("detail", "StoreGameLog did not accept the game"))
        except Exception as e:
            note_failure("upload", "client_error", f"{type(e).__name__}: {e}", exc=e)
            failures += 1

        if persist:
            config_manager.update_game_completion(assignment_id, table_id, upload_ok)

        processed += 1

        if per_game_delay and per_game_delay > 0:
            time.sleep(per_game_delay)

    return {
        "processed": processed,
        "successes": successes,
        "failures": failures,
        "limit_reached": limit_reached,
    }


def main():
    args = parse_args()
    configure_logging()
    setup_logging("scrape_replays")
    logger = logging.getLogger("scrape_replays")

    # Validate required config values
    missing = []
    if not getattr(config, "API_KEY", None):
        missing.append("API_KEY")
    if not getattr(config, "BGA_EMAIL", None):
        missing.append("BGA_EMAIL")
    if not getattr(config, "BGA_PASSWORD", None):
        missing.append("BGA_PASSWORD")

    if missing:
        print("ERROR: Missing required values in config.py:")
        for k in missing:
            print(f" - {k}")
        sys.exit(1)

    # Prepare API client
    api = APIClient(
        api_key=config.API_KEY,
        base_url=getattr(
            config, "API_BASE_URL", "https://bga-tm-scraper-functions.azurewebsites.net/api"
            # config, "API_BASE_URL", "http://localhost:7184/api"
        ),
        version=GUI_BUILD_VERSION,
    )
    # Allow customizing request timeout via config if present
    api.timeout = getattr(config, "TIMEOUT", 60)

    # Cap the count at 200
    requested_count = max(1, min(int(args.count or 200), 200))
    logger.info(f"Requesting new assignment for {config.BGA_EMAIL} (count={requested_count})")

    assignment = request_assignment(api, config.BGA_EMAIL, requested_count)
    if not assignment:
        print("No assignment available (API returned no data).")
        sys.exit(0)

    assignment_type = str(assignment.get("assignmentType", "")).lower()
    if assignment_type != "replayscraping":
        print(f"Assignment type '{assignment.get('assignmentType')}' not supported by this CLI.")
        sys.exit(0)

    games = assignment.get("games", [])
    if not games:
        print("Assignment contains no games.")
        sys.exit(0)

    logger.info(f"Received replay scraping assignment with {len(games)} games")

    # Prepare scraper and parser
    headless = True
    per_game_delay = getattr(config, "REQUEST_DELAY", 0.0)

    scraper = TMScraper(
        chromedriver_path=getattr(config, "CHROMEDRIVER_PATH", None),
        chrome_path=getattr(config, "CHROME_PATH", None),
        request_delay=per_game_delay,
        headless=headless,
        email=config.BGA_EMAIL,
        password=config.BGA_PASSWORD,
    )

    if not scraper.start_browser_and_login():
        print("Authentication failed. Verify your BGA credentials and Chromedriver/Chrome settings in config.py.")
        sys.exit(1)

    parser = Parser()

    try:
        result = scraping_loop(
            api=api,
            scraper=scraper,
            parser=parser,
            games=games,
            per_game_delay=per_game_delay,
            email=config.BGA_EMAIL,
            logger=logger,
        )

        # Summary
        print("")
        print("Replay scraping summary")
        print("----------------------")
        print(f"Processed:  {result['processed']}")
        print(f"Successful: {result['successes']}")
        print(f"Failed:     {result['failures']}")

    finally:
        # Always close the browser
        try:
            scraper.close_browser()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nInterrupted by user.")
        sys.exit(130)
