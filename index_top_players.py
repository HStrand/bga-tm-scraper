"""
Index Top Players Script
Fetches updated player list from BGA, updates via API, and indexes games for top 100 players by Elo
"""

import argparse
import json
import os
import time
import requests
import logging
from datetime import datetime
from typing import List, Dict, Optional, Tuple

import config
from bga_tm_scraper.bga_session import BGASession
from bga_tm_scraper.scraper import TMScraper
from bga_tm_scraper.parser import Parser
from gui.api_client import APIClient
from gui.version import BUILD_VERSION

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# BGA constants
BASE_URL = 'https://boardgamearena.com'
RANKING_URL = '/gamepanel/gamepanel/getRanking.html'

# Recycle the browser every N successfully-attempted games to dodge Chrome
# memory leaks / session decay during long indexing runs.
BROWSER_RECYCLE_EVERY = 200

# The last fetched leaderboard, sorted by Elo with ranks, for --skip-leaderboard.
LEADERBOARD_CACHE = os.path.join('data', 'registry', 'leaderboard.json')


def stamp() -> str:
    """Time prefix for progress lines, so a log shows how fast the job runs."""
    return datetime.now().strftime('%m-%d %H:%M:%S')


class BrowserUnavailable(RuntimeError):
    """The browser could not be brought back; the job stops instead of failing every player."""


def restart_browser_patiently(scraper: TMScraper, waits=(15, 60, 120, 300, 600)) -> bool:
    """
    Restart the browser and log in again, trying for a while before giving up. After the
    machine wakes from sleep the network can take a moment, and a login that fails then is
    no reason to end the job.
    """
    if scraper.restart_browser():
        return True
    for wait in waits:
        print(f"  ⏳ {stamp()} Browser restart failed - trying again in {wait}s")
        time.sleep(wait)
        if scraper.restart_browser():
            return True
    return False


def save_leaderboard_cache(players_by_elo: List[Dict]) -> None:
    os.makedirs(os.path.dirname(LEADERBOARD_CACHE), exist_ok=True)
    ranked = [dict(player, rank=rank) for rank, player in enumerate(players_by_elo, 1)]
    with open(LEADERBOARD_CACHE, 'w', encoding='utf-8') as f:
        json.dump({'fetched_at': datetime.now().isoformat(timespec='seconds'), 'players': ranked},
                  f, ensure_ascii=False)


def load_leaderboard_cache() -> Dict:
    if not os.path.exists(LEADERBOARD_CACHE):
        raise RuntimeError(f"--skip-leaderboard needs {LEADERBOARD_CACHE}, written by a run that fetched "
                           f"the leaderboard. Run once without the option.")
    with open(LEADERBOARD_CACHE, encoding='utf-8') as f:
        return json.load(f)


def fetch_players(num_players: Optional[int] = None) -> List[Dict]:
    """
    Fetch Terraforming Mars players from BGA leaderboard.

    If num_players is None, fetch the entire leaderboard until exhausted.

    Returns:
        list: List of player dictionaries with id, name, country, elo, updatedAt
    """
    print("\n" + "="*80)
    print("STEP 1: Fetching players from BGA")
    print("="*80)

    session = BGASession(
        email=config.BGA_EMAIL,
        password=config.BGA_PASSWORD,
        chromedriver_path=config.CHROMEDRIVER_PATH,
        chrome_path=config.CHROME_PATH,
        headless=True
    )

    print("Logging into BGA...")
    if not session.login():
        raise RuntimeError("Failed to login to BGA")

    params = {'game': 1924}
    players = []

    if num_players is None:
        print("Fetching full leaderboard...")
    else:
        print(f"Fetching up to {num_players} players from leaderboard...")

    start = 0
    while True:
        params['start'] = start
        data = None
        for attempt in range(1, 6):
            try:
                resp = session.get(f'{BASE_URL}{RANKING_URL}', params=params)
                data = resp.json()
                break
            except (requests.exceptions.RequestException, ValueError) as e:
                wait = 10 * attempt
                print(f"Leaderboard request failed at start={start} (attempt {attempt}/5): {e}; retrying in {wait}s")
                time.sleep(wait)
        if data is None:
            raise RuntimeError(f"Leaderboard fetch failed repeatedly at start={start}")

        if 'data' not in data or 'ranks' not in data['data']:
            print(f"Unexpected response format at start={start}")
            break

        ranks_data = data['data']['ranks']
        if not ranks_data:
            print(f"No more players found at start={start}")
            break

        for player in ranks_data:
            if num_players is not None and len(players) >= num_players:
                break

            try:
                player_id = int(player['id'])
                player_name = player['name']
                country = player['country']['name'] if player.get('country') else 'Unknown'
                elo = int(round(float(player['ranking']))) - 1300
                updated_at = str(datetime.utcnow())
                players.append({
                    'playerId': player_id, 
                    'name': player_name, 
                    'country': country,
                    'elo': elo, 
                    'updatedAt': updated_at
                })

            except (KeyError, ValueError, TypeError) as e:
                print(f"Error parsing player data: {e}, player: {player}")
                continue

        # If we got fewer than 10 players, we've reached the end
        if len(ranks_data) < 10:
            break

        if num_players is not None and len(players) >= num_players:
            break

        if len(players) % 100 == 0:
            print(f"Fetched {len(players)} players so far...")

        start += 10
    
    # Close the session
    session.close_browser()
    
    print(f"\n✅ Successfully fetched {len(players)} players")
    return players


def update_players_via_api(api_client: APIClient, players: List[Dict]) -> bool:
    """
    Update players via the API
    
    Args:
        api_client: APIClient instance
        players: List of player dictionaries
        
    Returns:
        bool: True if successful
    """
    print("\n" + "="*80)
    print("STEP 2: Updating players via API")
    print("="*80)
    
    print(f"Uploading {len(players)} players to API...")
    success = api_client.update_players(players)
    
    if success:
        print("✅ Successfully updated players via API")
    else:
        print("❌ Failed to update players via API")
    
    return success


def create_scraper_config() -> Dict:
    """
    Create scraper configuration from config.py
    
    Returns:
        dict: Configuration dictionary for scraper
    """
    return {
        'BGA_EMAIL': config.BGA_EMAIL,
        'BGA_PASSWORD': config.BGA_PASSWORD,
        'CHROME_PATH': config.CHROME_PATH,
        'CHROMEDRIVER_PATH': config.CHROMEDRIVER_PATH,
        'REQUEST_DELAY': config.REQUEST_DELAY,
        'CURRENT_SPEED': config.CURRENT_SPEED,
        'SPEED_PROFILE': config.SPEED_PROFILE
    }


def initialize_scraper() -> Tuple[TMScraper, Parser]:
    """
    Initialize scraper and parser
    
    Returns:
        tuple: (scraper, parser) instances
    """
    print("\n" + "="*80)
    print("Initializing scraper...")
    print("="*80)
    
    scraper = TMScraper(
        chromedriver_path=config.CHROMEDRIVER_PATH,
        chrome_path=config.CHROME_PATH,
        request_delay=config.REQUEST_DELAY,
        headless=True,
        email=config.BGA_EMAIL,
        password=config.BGA_PASSWORD
    )
    
    # Override speed settings
    scraper.speed_settings = config.CURRENT_SPEED
    scraper.speed_profile = config.SPEED_PROFILE
    
    parser = Parser()
    
    print("Starting browser and logging in...")
    if not scraper.start_browser_and_login():
        raise RuntimeError("Failed to start browser and login")
    
    print("✅ Scraper initialized successfully")
    return scraper, parser


def index_games_for_player(
    scraper: TMScraper,
    parser: Parser,
    api_client: APIClient,
    player_id: str,
    player_name: str,
    early_stop: bool = False,
    min_seconds_per_game: float = 0.0
) -> Tuple[int, int]:
    """
    Index games for a single player
    
    Args:
        scraper: TMScraper instance
        parser: Parser instance
        api_client: APIClient instance
        player_id: Player ID to index
        player_name: Player name for display
        
    Returns:
        tuple: (successful_count, failed_count)
    """
    print(f"\n  🔍 Indexing games for {player_name} (ID: {player_id})...")
    
    try:
        # Get already indexed games from API
        indexed_games = api_client.get_indexed_games_by_player(player_id)
        print(f"  Found {len(indexed_games)} already indexed games")
        
        # Scrape player's game history (with early stop if we hit already-indexed games)
        print(f"  Scraping game history...")
        known_game_ids = set(indexed_games) if indexed_games and early_stop else None
        games_data = scraper.scrape_player_game_history(player_id, max_clicks=1000, known_game_ids=known_game_ids,
                                                        use_http=True)
        
        if not games_data:
            print(f"  ⚠️ No games found for player {player_id}")
            return 0, 0
        
        print(f"  Found {len(games_data)} total games")
        
        # Filter out already indexed games
        new_games = [game for game in games_data if game['table_id'] not in indexed_games]
        print(f"  Processing {len(new_games)} new games (skipping {len(indexed_games)} already indexed)")
        
        successful = 0
        failed = 0
        player_started = time.monotonic()
        
        # Process each new game
        for i, game_info in enumerate(new_games, 1):
            table_id = game_info['table_id']
            game_started = time.monotonic()

            # Proactive recycle to dodge Chrome memory leaks during long runs.
            games_since_recycle = getattr(scraper, '_games_since_recycle', 0)
            if games_since_recycle >= BROWSER_RECYCLE_EVERY:
                print(f"  ♻️  Recycling browser after {games_since_recycle} games...")
                if restart_browser_patiently(scraper):
                    scraper._games_since_recycle = 0
                else:
                    raise BrowserUnavailable(f"browser restart failed while indexing {player_name}")

            result = None
            try:
                # Scrape table only (in memory)
                result = scraper.scrape_table_only(table_id, player_id, save_raw=False, raw_data_dir=None,
                                                   use_http=True)

                # The history page gave no usable date and the JSON route carries none in the
                # table page's form: take this game through the browser for its date.
                if (result and result.get('success') and result.get('source') == 'http'
                        and not game_info.get('parsed_datetime')):
                    result = scraper.scrape_table_only(table_id, player_id, save_raw=False,
                                                       raw_data_dir=None, use_http=False)
                
                if result and result.get('success'):
                    game_mode = result.get('game_mode', 'Normal mode')
                    
                    # Fallback to table date if game history date is invalid
                    if not game_info.get('parsed_datetime'):
                        table_date_info = result.get('game_date_info')
                        if table_date_info:
                            game_info['raw_datetime'] = table_date_info.get('raw_datetime', 'unknown')
                            game_info['parsed_datetime'] = table_date_info.get('parsed_datetime')
                    
                    elo_data = result.get('elo_data', {})
                    version = result.get('version')
                    
                    # Convert EloData objects to dictionaries
                    players_list = []
                    if elo_data:
                        for player_name_key, elo_obj in elo_data.items():
                            player_dict = {
                                'player_name': elo_obj.player_name or player_name_key,
                                'player_id': elo_obj.player_id,
                                'position': elo_obj.position,
                                'arena_points': elo_obj.arena_points,
                                'arena_points_change': elo_obj.arena_points_change,
                                'game_rank': elo_obj.game_rank,
                                'game_rank_change': elo_obj.game_rank_change
                            }
                            players_list.append(player_dict)
                    
                    # Create game data structure for API
                    game_api_data = {
                        'table_id': table_id,
                        'raw_datetime': game_info['raw_datetime'],
                        'parsed_datetime': game_info['parsed_datetime'],
                        'game_mode': game_mode,
                        'version': version,
                        'player_perspective': player_id,
                        'scraped_at': result.get('scraped_at'),
                        'players': players_list,
                        'map': result.get('map'),
                        'prelude_on': result.get('prelude_on'),
                        'colonies_on': result.get('colonies_on'),
                        'corporate_era_on': result.get('corporate_era_on'),
                        'draft_on': result.get('draft_on'),
                        'beginners_corporations_on': result.get('beginners_corporations_on'),
                        'game_speed': result.get('game_speed')
                    }
                    
                    # Upload to API
                    if api_client.update_single_game(game_api_data, indexed_by_email=config.BGA_EMAIL):
                        successful += 1
                        print(f"    {stamp()} [{i}/{len(new_games)}] ✅ Game {table_id} ({game_mode}) indexed")
                    else:
                        failed += 1
                        print(f"    {stamp()} [{i}/{len(new_games)}] ❌ Failed to upload game {table_id}")
                else:
                    failed += 1
                    print(f"    {stamp()} [{i}/{len(new_games)}] ❌ Failed to scrape game {table_id}")
                
            except Exception as e:
                failed += 1
                logger.error(f"Error processing game {table_id}: {e}")
                print(f"    {stamp()} [{i}/{len(new_games)}] ❌ Error processing game {table_id}: {e}")

            # Only games that went through the browser wear it out.
            if not (result and result.get('source') == 'http'):
                scraper._games_since_recycle = getattr(scraper, '_games_since_recycle', 0) + 1

            # If the game failed because Chrome died, restart the browser before
            # the next iteration so we don't churn through the rest of the queue
            # against a dead session.
            if (not result or not result.get('success')) and not scraper.is_driver_alive():
                print(f"  ⚠️  WebDriver session is dead — restarting browser...")
                if restart_browser_patiently(scraper):
                    scraper._games_since_recycle = 0
                else:
                    raise BrowserUnavailable(f"browser restart failed while indexing {player_name}")

            # Delay between games: the configured delay, and no faster than the set pace
            pause = max(config.REQUEST_DELAY, min_seconds_per_game - (time.monotonic() - game_started))
            if pause > 0:
                time.sleep(pause)
        
        elapsed = time.monotonic() - player_started
        rate = f", {(successful + failed) * 3600 / elapsed:.0f} games/hour" if elapsed > 0 and new_games else ""
        print(f"  📊 {stamp()} Player {player_name}: {successful}/{len(new_games)} games indexed successfully "
              f"in {elapsed / 60:.1f} min{rate}")
        return successful, failed

    except BrowserUnavailable:
        raise
    except Exception as e:
        logger.error(f"Error indexing games for player {player_id}: {e}")
        print(f"  ❌ Error indexing player {player_id}: {e}")
        return 0, 0


def main():
    """Main execution function"""
    arg_parser = argparse.ArgumentParser(description="Index top BGA Terraforming Mars players")
    arg_parser.add_argument("--player-id", type=str, default=None,
                            help="Index a single player by ID (skips leaderboard fetch)")
    arg_parser.add_argument("-n", type=int, default=100,
                            help="Number of top players to index (default: 100)")
    arg_parser.add_argument("--start-rank", type=int, default=None,
                            help="Start rank (1-indexed, inclusive). Use with --end-rank to index a rank range.")
    arg_parser.add_argument("--end-rank", type=int, default=None,
                            help="End rank (1-indexed, inclusive). Use with --start-rank to index a rank range.")
    arg_parser.add_argument("--skip-leaderboard", action="store_true",
                            help=f"Take the players from the leaderboard saved by the last full run "
                                 f"({LEADERBOARD_CACHE}) and do not refresh the Players table.")
    arg_parser.add_argument("--leaderboard-top", type=int, default=None,
                            help="Fetch only the first N players of the leaderboard (it is in rank order) "
                                 "instead of all of it. Must cover --end-rank.")
    arg_parser.add_argument("--min-seconds-per-game", type=float, default=1.0,
                            help="Pace: start at most one game per this many seconds (default: 1.0).")
    args = arg_parser.parse_args()

    if (args.start_rank is None) != (args.end_rank is None):
        arg_parser.error("--start-rank and --end-rank must be used together")
    if args.start_rank is not None and args.start_rank > args.end_rank:
        arg_parser.error("--start-rank must be <= --end-rank")
    if args.start_rank is not None and args.start_rank < 1:
        arg_parser.error("--start-rank must be >= 1")

    print("\n" + "="*80)
    print(f"BGA TM Scraper - Index Top {args.n} Players")
    print("="*80)
    print(f"Version: {BUILD_VERSION}")
    print(f"Started at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    start_time = datetime.now()

    try:
        # Initialize API client
        api_client = APIClient(api_key=config.API_KEY, version=BUILD_VERSION)

        if args.player_id:
            # Single-player mode: skip leaderboard fetch and player update
            print(f"\nSingle-player mode: indexing player {args.player_id}")

            scraper, parser = initialize_scraper()

            try:
                successful, failed = index_games_for_player(
                    scraper, parser, api_client, args.player_id, "Unknown",
                    early_stop=False, min_seconds_per_game=args.min_seconds_per_game
                )
            finally:
                scraper.close_browser()

            elapsed_time = datetime.now() - start_time
            print("\n" + "="*80)
            print("FINAL SUMMARY")
            print("="*80)
            print(f"Games indexed: {successful}")
            print(f"Games failed: {failed}")
            if successful + failed > 0:
                success_rate = (successful / (successful + failed)) * 100
                print(f"Success rate: {success_rate:.1f}%")
            print(f"Time elapsed: {str(elapsed_time).split('.')[0]}")
            print(f"Completed at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            print("="*80)
            return

        # Full mode: fetch leaderboard and index selected rank range
        # Step 1: Always fetch the full leaderboard so the Players table
        # gets updated Elo for everyone, not just the slice being indexed.
        if args.start_rank is not None:
            slice_start = args.start_rank - 1
            slice_end = args.end_rank
            range_label = f"ranks {args.start_rank}-{args.end_rank}"
        else:
            slice_start = 0
            slice_end = args.n
            range_label = f"top {args.n}"

        if args.skip_leaderboard:
            cache = load_leaderboard_cache()
            print(f"\nSkipping the leaderboard refresh: using the one fetched at {cache.get('fetched_at')}")
            top_100 = [p for p in cache['players'] if slice_start < p['rank'] <= slice_end]
            top_100.sort(key=lambda p: p['rank'])
            if len(top_100) != slice_end - slice_start:
                raise RuntimeError(f"The saved leaderboard holds {len(top_100)} of the "
                                   f"{slice_end - slice_start} players for {range_label}.")
        else:
            if args.leaderboard_top is not None and args.leaderboard_top < slice_end:
                raise RuntimeError(f"--leaderboard-top {args.leaderboard_top} does not cover {range_label}")
            players = fetch_players(num_players=args.leaderboard_top)

            # Step 2: Update players via API
            update_players_via_api(api_client, players)

            players_by_elo = sorted(players, key=lambda x: x['elo'], reverse=True)
            save_leaderboard_cache(players_by_elo)
            top_100 = players_by_elo[slice_start:slice_end]

        # Step 3: Index the selected rank range
        print("\n" + "="*80)
        print(f"STEP 3: Indexing games for {range_label} players by Elo")
        print("="*80)

        print(f"\n{range_label.capitalize()} players by Elo:")
        for i, player in enumerate(top_100, slice_start + 1):
            print(f"  {i}. {player['name']} (Elo: {player['elo']}, ID: {player['playerId']})")

        # Initialize scraper
        scraper, parser = initialize_scraper()

        # Track overall stats
        total_successful = 0
        total_failed = 0
        players_processed = 0
        players_failed = 0

        # Index games for each player
        print("\n" + "="*80)
        print("Processing players...")
        print("="*80)

        for i, player in enumerate(top_100, slice_start + 1):
            player_id = str(player['playerId'])
            player_name = player['name']

            print(f"\n{stamp()} [{i}/{slice_end}] Processing {player_name} (Elo: {player['elo']})")

            # A player is never started on a dead browser: every one after it would fail too.
            if not scraper.is_driver_alive() and not restart_browser_patiently(scraper):
                raise BrowserUnavailable(f"no browser before player {player_name} (rank {i})")

            try:
                successful, failed = index_games_for_player(
                    scraper, parser, api_client, player_id, player_name,
                    min_seconds_per_game=args.min_seconds_per_game
                )
                total_successful += successful
                total_failed += failed
                players_processed += 1
            except BrowserUnavailable:
                raise
            except Exception as e:
                logger.error(f"Failed to process player {player_name}: {e}")
                print(f"  ❌ Failed to process player: {e}")
                players_failed += 1

        # Close browser
        scraper.close_browser()

        # Final summary
        elapsed_time = datetime.now() - start_time

        print("\n" + "="*80)
        print("FINAL SUMMARY")
        print("="*80)
        print(f"Players processed: {players_processed}/{len(top_100)}")
        print(f"Players failed: {players_failed}/{len(top_100)}")
        print(f"Total games indexed: {total_successful}")
        print(f"Total games failed: {total_failed}")
        if total_successful + total_failed > 0:
            success_rate = (total_successful / (total_successful + total_failed)) * 100
            print(f"Success rate: {success_rate:.1f}%")
        print(f"Time elapsed: {str(elapsed_time).split('.')[0]}")
        print(f"Completed at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print("="*80)

    except Exception as e:
        logger.error(f"Fatal error in main: {e}", exc_info=True)
        print(f"\n❌ Fatal error: {e}")
        raise


if __name__ == "__main__":
    main()
