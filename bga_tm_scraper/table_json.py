"""
A game's index data from BGA's tableinfos document.

The table page fills itself in from table/table/tableinfos.html?id=<table>. This module turns
that document into the same values the table page parser reads off the rendered page (game
mode, speed, map, expansions, each player's position and ratings) plus the replay version,
which the document carries as `siteversion`. Returns None whenever the document does not
hold everything, so the caller can take the game through the browser instead.
"""
import html
import math
from typing import Any, Dict, Optional

from .parser import EloData

# Option ids of Terraforming Mars on BGA
OPT_BEGINNERS_CORPORATIONS = '100'
OPT_CORPORATE_ERA = '101'
OPT_DRAFT = '103'
OPT_PRELUDE = '104'
OPT_MAP = '107'
OPT_COLONIES = '108'
OPT_GAME_SPEED = '200'
OPT_GAME_MODE = '201'

# BGA shows a rating as the stored value minus this.
ELO_OFFSET = 1300
# The league whose players are ranked by arena points (shown as "N pts" on the table page).
ELITE_LEAGUE = 5


def option_text(options: Dict[str, Any], option_id: str) -> Optional[str]:
    """The displayed name of an option's selected value, or None when it cannot be read."""
    option = options.get(option_id)
    if not isinstance(option, dict):
        return None
    values, value = option.get('values'), option.get('value')
    if value is None or value == '':
        return None
    entry = None
    if isinstance(values, dict):
        entry = values.get(str(value))
    elif isinstance(values, list):
        try:
            entry = values[int(value)]
        except (ValueError, IndexError):
            entry = None
    if not isinstance(entry, dict) or not entry.get('name'):
        return None
    return html.unescape(str(entry['name'])).strip()


def _number(value: Any) -> Optional[float]:
    try:
        return None if value is None or value == '' else float(value)
    except (TypeError, ValueError):
        return None


def _player(entry: Dict[str, Any]) -> Optional[EloData]:
    player_id = entry.get('player_id')
    name = entry.get('name')
    position = _number(entry.get('gamerank'))
    if not player_id or not name or position is None:
        return None
    # The page shows a player who left the game, or one sharing a seat, differently from what
    # this document holds; such games go through the browser.
    if entry.get('type') != 'real' or str(entry.get('finish_game')) != '1':
        return None
    elo = EloData(player_name=str(name), player_id=str(player_id), position=int(position))

    rank_after = _number(entry.get('rank_after_game'))
    point_win = _number(entry.get('point_win'))
    if rank_after is not None:
        elo.game_rank = math.floor(rank_after) - ELO_OFFSET
        if point_win is not None:
            # The page shows the difference between the two displayed ratings.
            elo.game_rank_change = math.floor(rank_after) - math.floor(rank_after - point_win)

    # An arena rating reads LLL.EEEE: league and league points before the point, arena points
    # after it. The page shows arena points only for the elite league.
    arena_after = _number(entry.get('arena_after_game'))
    arena_win = _number(entry.get('arena_points_win'))
    elite = arena_after is not None and int(arena_after) // 100 == ELITE_LEAGUE
    if elite:
        elo.arena_points = int(round((arena_after - int(arena_after)) * 10000))
    if arena_win is not None:
        # The change has the same two parts: league points (whole) and arena points (ten-thousandths).
        league_part = int(round(arena_win))
        if elite:
            # Elite players see arena points, also on the game that promoted them.
            elo.arena_points_change = int(round((arena_win - league_part) * 10000))
        elif league_part != 0:
            # Below the elite league the page shows the league points won or lost. A promotion
            # adds 100 for the league and takes away the 10 points it cost.
            elo.arena_points_change = int(math.copysign(abs(league_part) % 10, league_part))
        elif arena_win >= 0:
            # Shown as "+0". A small loss shows "0", which the page parser does not read.
            elo.arena_points_change = 0
    return elo


def table_result_from_json(infos: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Index data for one finished game from the `data` part of a tableinfos document.

    Returns the keys scrape_table_only puts in its result (game_mode, map, the expansion
    switches, game_speed, elo_data keyed by player name, player_ids, version), or None.
    """
    if not isinstance(infos, dict):
        return None
    options = infos.get('options')
    result = infos.get('result')
    version = infos.get('siteversion')
    if not isinstance(options, dict) or not isinstance(result, dict) or not version:
        return None
    players = result.get('player')
    if not isinstance(players, list) or not players:
        return None

    elo_data: Dict[str, EloData] = {}
    for entry in players:
        player = _player(entry) if isinstance(entry, dict) else None
        if player is None:
            return None
        elo_data[player.player_name] = player

    game_mode = option_text(options, OPT_GAME_MODE)
    game_speed = option_text(options, OPT_GAME_SPEED)
    map_name = option_text(options, OPT_MAP)
    if not game_mode or not game_speed or not map_name:
        return None

    def switch(option_id: str, on_text: str) -> Optional[bool]:
        text = option_text(options, option_id)
        return None if text is None else text.lower() == on_text

    return {
        'game_mode': game_mode,
        'map': map_name,
        'corporate_era_on': switch(OPT_CORPORATE_ERA, 'on'),
        'prelude_on': switch(OPT_PRELUDE, 'on'),
        'draft_on': switch(OPT_DRAFT, 'yes'),
        'colonies_on': switch(OPT_COLONIES, 'on'),
        'beginners_corporations_on': switch(OPT_BEGINNERS_CORPORATIONS, 'yes'),
        'game_speed': game_speed,
        'player_ids': [p.player_id for p in elo_data.values()],
        'elo_data': elo_data,
        'version': str(version),
    }
