"""開幕週ゲームJSONを teams / games へUPSERTする。
play_by_play はデータ量が大きく運用上使用しないため、デフォルト無効。
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from .db import upsert_game_team_stats, upsert_games, upsert_play_by_play, upsert_players, upsert_player_game_stats, upsert_teams, fetch_player_id_map
from .config import SCRAPER_ROOT
from .player_boxscore import is_player_total_boxscore

_JST = timezone(timedelta(hours=9))
_TEAM_NAME_TO_ID_CACHE: dict[str, str] | None = None


def _unix_to_jst_str(unix_ts: int | None) -> str | None:
    """Unix秒タイムスタンプをJST の 'YYYY-MM-DD HH:MM' 文字列に変換する"""
    if unix_ts is None:
        return None
    return datetime.fromtimestamp(unix_ts, tz=_JST).strftime('%Y-%m-%d %H:%M')


def _unix_to_jst_date(unix_ts: int | None) -> str | None:
    """Unix秒タイムスタンプをJST の 'YYYY-MM-DD' 文字列に変換する"""
    if unix_ts is None:
        return None
    return datetime.fromtimestamp(unix_ts, tz=_JST).strftime('%Y-%m-%d')


def _season_year_from_date(game_date: str | None) -> int | None:
    """game_date ('YYYY-MM-DD') からシーズン開始年（Season Year）を返す。

    Bリーグのシーズンは10月〜翌年5月を1シーズンとし、
    シーズン開始月（10月）時点の年を season year とする。

    例: 2024-10-15 → 2024, 2025-01-10 → 2024, 2025-05-20 → 2024, 2025-10-05 → 2025
    """
    if game_date is None:
        return None
    try:
        d = datetime.strptime(game_date, '%Y-%m-%d')
    except ValueError:
        return None
    if d.month >= 10:
        return d.year
    elif d.month <= 5:
        return d.year - 1
    else:
        # 6〜9月はオフシーズン。通常は試合なし。念のため当該年を返す（次シーズン開始年）
        return d.year


def _game_type(setu: int | None) -> str | None:
    """節（Setu）からゲームタイプを返す。
    RS: Regular Season (setu <= 100)
    CS: Championship Series (setu >= 101)
    """
    if setu is None:
        return None
    return 'CS' if setu >= 101 else 'RS'


def _to_int(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip() == '':
        return None
    return int(value)


def _to_int_or_none(value: Any) -> int | None:
    try:
        return _to_int(value)
    except Exception:
        return None


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip() == '':
        return None
    return float(value)


def _normalize_optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _normalize_team_name_key(value: Any) -> str | None:
    text = _normalize_optional_text(value)
    if text is None:
        return None
    return text.replace(' ', '').replace('　', '').lower()


def _build_team_name_to_id_index_from_local_games() -> dict[str, str]:
    """scraper/data 配下の games_*.json から team_name/short_name -> team_id を構築する。"""
    global _TEAM_NAME_TO_ID_CACHE
    if _TEAM_NAME_TO_ID_CACHE is not None:
        return _TEAM_NAME_TO_ID_CACHE

    index: dict[str, str] = {}
    data_dir = SCRAPER_ROOT / 'data'
    for path in sorted(data_dir.glob('games_*.json')):
        try:
            payload = json.loads(path.read_text(encoding='utf-8'))
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue

        for item in payload.get('games', []):
            if not isinstance(item, dict):
                continue
            game = item.get('game', {})
            if not isinstance(game, dict):
                continue

            for side in ('Home', 'Away'):
                team_id = game.get(f'{side}TeamID')
                if team_id is None:
                    continue
                team_id_str = str(team_id)
                for field in (f'{side}TeamNameJ', f'{side}TeamShortNameJ', f'{side}TeamNameE', f'{side}TeamShortNameE'):
                    key = _normalize_team_name_key(game.get(field))
                    if key:
                        index.setdefault(key, team_id_str)

    _TEAM_NAME_TO_ID_CACHE = index
    return index


def _resolve_team_id_from_game(game: dict[str, Any], side: str) -> str | None:
    direct = game.get(f'{side}TeamID')
    if direct is not None:
        return str(direct)

    index = _build_team_name_to_id_index_from_local_games()
    for field in (f'{side}TeamNameJ', f'{side}TeamShortNameJ', f'{side}TeamNameE', f'{side}TeamShortNameE'):
        key = _normalize_team_name_key(game.get(field))
        if key and key in index:
            return index[key]
    return None


def _normalize_source_tab(value: Any) -> int | None:
    text = _normalize_optional_text(value)
    if text is None:
        return None
    if text == 'fallback_html':
        return 0
    return _to_int_or_none(text)


def _safe_div(numerator: float, denominator: float) -> float | None:
    if denominator == 0:
        return None
    return numerator / denominator


def _select_full_game_summary(item: dict[str, Any]) -> dict[str, Any] | None:
    summaries = item.get('summaries', [])
    if not summaries:
        return None

    period_18 = [summary for summary in summaries if _to_int(summary.get('PeriodCategory')) == 18]
    if period_18:
        return period_18[0]

    return max(summaries, key=lambda summary: _to_int(summary.get('PeriodCategory')) or 0)


def _summary_side(
    summary: dict[str, Any],
    prefix: str,
    *,
    score_total: Any,
    schedule_key: int,
) -> dict[str, Any]:
    fg2m = _to_int(summary.get(f'{prefix}TeamPT2M')) or 0
    fg3m = _to_int(summary.get(f'{prefix}TeamPT3M')) or 0
    ftm = _to_int(summary.get(f'{prefix}TeamFTM')) or 0
    points_from_shots = 2 * fg2m + 3 * fg3m + ftm
    points_from_score = _to_int(score_total)

    if points_from_score is not None and points_from_score != points_from_shots:
        raise ValueError(
            f'schedule_key={schedule_key}: {prefix.lower()} team points mismatch '
            f'(score={points_from_score}, shots={points_from_shots})'
        )

    return {
        'team_id': str(summary.get(f'{prefix}TeamID')) if summary.get(f'{prefix}TeamID') is not None else None,
        'team_name_j': summary.get(f'{prefix}TeamNameJ'),
        'points': points_from_score if points_from_score is not None else points_from_shots,
        'fgm': _to_int(summary.get(f'{prefix}TeamPTM')) or 0,
        'fga': _to_int(summary.get(f'{prefix}TeamPTA')) or 0,
        'fg2m': fg2m,
        'fg2a': _to_int(summary.get(f'{prefix}TeamPT2A')) or 0,
        'fg3m': fg3m,
        'fg3a': _to_int(summary.get(f'{prefix}TeamPT3A')) or 0,
        'ftm': ftm,
        'fta': _to_int(summary.get(f'{prefix}TeamFTA')) or 0,
        'off_rebounds': _to_int(summary.get(f'{prefix}TeamRB_OFF')) or 0,
        'def_rebounds': _to_int(summary.get(f'{prefix}TeamRB_DEF')) or 0,
        'total_rebounds': _to_int(summary.get(f'{prefix}TeamRB_TOT')) or 0,
        'assists': _to_int(summary.get(f'{prefix}TeamAS')) or 0,
        'steals': _to_int(summary.get(f'{prefix}TeamST')) or 0,
        'blocks': _to_int(summary.get(f'{prefix}TeamBS')) or 0,
        'blocks_received': _to_int(summary.get(f'{prefix}TeamBSON')) or 0,
        'turnovers': _to_int(summary.get(f'{prefix}TeamTO')) or 0,
        'fouls': _to_int(summary.get(f'{prefix}TeamFOUL')) or 0,
        'fouls_drawn': _to_int(summary.get(f'{prefix}TeamFOULON')) or 0,
        'fast_break_points': _to_int(summary.get(f'{prefix}TeamPTFB')) or 0,
        'second_chance_points': _to_int(summary.get(f'{prefix}TeamPT2ND')) or 0,
        'points_in_paint': _to_int(summary.get(f'{prefix}TeamPT2IN')) or 0,
        'points_from_turnover': _to_int(summary.get(f'{prefix}TeamPTPFT')) or 0,
    }


def _estimate_possession(team: dict[str, Any], opp: dict[str, Any]) -> float:
    team_or = team['off_rebounds']
    opp_dr = opp['def_rebounds']
    opp_or = opp['off_rebounds']
    team_dr = team['def_rebounds']

    team_or_rate = team_or / (team_or + opp_dr) if (team_or + opp_dr) > 0 else 0.0
    opp_or_rate = opp_or / (opp_or + team_dr) if (opp_or + team_dr) > 0 else 0.0

    team_poss = team['fga'] + 0.4 * team['fta'] - 1.07 * team_or_rate * (team['fga'] - team['fgm']) + team['turnovers']
    opp_poss = opp['fga'] + 0.4 * opp['fta'] - 1.07 * opp_or_rate * (opp['fga'] - opp['fgm']) + opp['turnovers']

    return 0.5 * (team_poss + opp_poss)


def _build_game_team_stat_row(
    *,
    schedule_key: int,
    game: dict[str, Any],
    team: dict[str, Any],
    opp: dict[str, Any],
    is_home: bool,
) -> dict[str, Any]:
    points = float(team['points'])
    fgm = float(team['fgm'])
    fga = float(team['fga'])
    fg2m = float(team['fg2m'])
    fg2a = float(team['fg2a'])
    fg3m = float(team['fg3m'])
    fg3a = float(team['fg3a'])
    ftm = float(team['ftm'])
    fta = float(team['fta'])
    turnovers = float(team['turnovers'])
    assists = float(team['assists'])

    opp_points = float(opp['points'])
    opp_fgm = float(opp['fgm'])
    opp_fga = float(opp['fga'])
    opp_fg2m = float(opp['fg2m'])
    opp_fg2a = float(opp['fg2a'])
    opp_fg3m = float(opp['fg3m'])
    opp_fg3a = float(opp['fg3a'])
    opp_ftm = float(opp['ftm'])
    opp_fta = float(opp['fta'])
    opp_turnovers = float(opp['turnovers'])
    opp_assists = float(opp['assists'])

    possession = _estimate_possession(team, opp)
    opp_possession = _estimate_possession(opp, team)

    periods = _to_int(game.get('GameCurrentPeriod')) or 4
    game_minutes = 40 + max(0, periods - 4) * 5
    team_minutes = game_minutes * 5
    pace = _safe_div(40 * (possession + opp_possession), 2 * (team_minutes / 5))

    efg_pct = _safe_div(fgm + 0.5 * fg3m, fga)
    ts_pct = _safe_div(points, 2 * (fga + 0.44 * fta))
    off_rtg = _safe_div(100 * points, possession)
    def_rtg = _safe_div(100 * opp_points, possession)

    opp_efg_pct = _safe_div(opp_fgm + 0.5 * opp_fg3m, opp_fga)
    opp_ts_pct = _safe_div(opp_points, 2 * (opp_fga + 0.44 * opp_fta))

    score_diff = points - opp_points

    return {
        'schedule_key': schedule_key,
        'team_id': team['team_id'],
        'opponent_team_id': opp['team_id'],
        'is_home': is_home,
        'points': team['points'],
        'fgm': team['fgm'],
        'fga': team['fga'],
        'fg_pct': _safe_div(fgm, fga),
        'fg2m': team['fg2m'],
        'fg2a': team['fg2a'],
        'fg2_pct': _safe_div(fg2m, fg2a),
        'fg3m': team['fg3m'],
        'fg3a': team['fg3a'],
        'fg3_pct': _safe_div(fg3m, fg3a),
        'ftm': team['ftm'],
        'fta': team['fta'],
        'ft_pct': _safe_div(ftm, fta),
        'off_rebounds': team['off_rebounds'],
        'def_rebounds': team['def_rebounds'],
        'total_rebounds': team['total_rebounds'],
        'assists': team['assists'],
        'steals': team['steals'],
        'blocks': team['blocks'],
        'blocks_received': team['blocks_received'],
        'turnovers': team['turnovers'],
        'fouls': team['fouls'],
        'fouls_drawn': team['fouls_drawn'],
        'fast_break_points': team['fast_break_points'],
        'second_chance_points': team['second_chance_points'],
        'points_in_paint': team['points_in_paint'],
        'possession': possession,
        'pace': pace,
        'off_rtg': off_rtg,
        'def_rtg': def_rtg,
        'net_rtg': (off_rtg - def_rtg) if (off_rtg is not None and def_rtg is not None) else None,
        'ast_rtg': _safe_div(100 * assists, possession),
        'tov_rtg': _safe_div(100 * turnovers, possession),
        'pft_rtg': _safe_div(float(team['points_from_turnover']), max(1.0, opp_turnovers)),
        'scp_rtg': _safe_div(float(team['second_chance_points']), max(1.0, float(team['off_rebounds']))),
        'efg_pct': efg_pct,
        'ts_pct': ts_pct,
        'ast_pct': _safe_div(100 * assists, fgm),
        'tov_pct': _safe_div(100 * turnovers, fga + 0.44 * fta + turnovers),
        'ast_tov_ratio': _safe_div(assists, turnovers),
        'play_pct': _safe_div(fgm, possession),
        'ft_freq': _safe_div(float(team['fouls_drawn']), max(1.0, fga + 0.44 * fta)),
        'ft_rate': _safe_div(fta, fga),
        'orb_pct': _safe_div(100 * float(team['off_rebounds']), float(team['off_rebounds'] + opp['def_rebounds'])),
        'drb_pct': _safe_div(100 * float(team['def_rebounds']), float(team['def_rebounds'] + opp['off_rebounds'])),
        'pft_pct': _safe_div(float(team['points_from_turnover']), points),
        'fbp_pct': _safe_div(float(team['fast_break_points']), points),
        'scp_pct': _safe_div(float(team['second_chance_points']), points),
        'pitp_pct': _safe_div(float(team['points_in_paint']), points),
        'pt2_attempt_pct': _safe_div(fg2a, fga + 0.44 * fta),
        'pt3_attempt_pct': _safe_div(fg3a, fga + 0.44 * fta),
        'pt2_points_share': _safe_div(2 * fg2m, points),
        'pt3_points_share': _safe_div(3 * fg3m, points),
        'ft_points_share': _safe_div(ftm, points),
        'shot_chances': fga + 0.44 * fta + turnovers,
        'eff': points + float(team['total_rebounds']) + assists + float(team['steals']) + float(team['blocks']) - (fga - fgm) - (fta - ftm) - turnovers,
        'close_win_3pts_or_less': 1 if (score_diff > 0 and score_diff <= 3) else 0,
        'close_loss_3pts_or_less': 1 if (score_diff < 0 and abs(score_diff) <= 3) else 0,
        'opp_possession': opp_possession,
        'opp_efg_pct': opp_efg_pct,
        'opp_ts_pct': opp_ts_pct,
        'opp_fg2_pct': _safe_div(opp_fg2m, opp_fg2a),
        'opp_fg3_pct': _safe_div(opp_fg3m, opp_fg3a),
        'opp_pt2_attempt_pct': _safe_div(opp_fg2a, opp_fga + 0.44 * opp_fta),
        'opp_pt3_attempt_pct': _safe_div(opp_fg3a, opp_fga + 0.44 * opp_fta),
        'opp_pt2_points_share': _safe_div(2 * opp_fg2m, opp_points),
        'opp_pt3_points_share': _safe_div(3 * opp_fg3m, opp_points),
        'opp_ft_points_share': _safe_div(opp_ftm, opp_points),
        'opp_ast_pct': _safe_div(100 * opp_assists, opp_fgm),
        'opp_ast_tov_ratio': _safe_div(opp_assists, opp_turnovers),
        'opp_ast_rtg': _safe_div(100 * opp_assists, opp_possession),
        'opp_tov_pct': _safe_div(100 * opp_turnovers, opp_fga + 0.44 * opp_fta + opp_turnovers),
        'opp_orb_pct': _safe_div(100 * float(opp['off_rebounds']), float(opp['off_rebounds'] + team['def_rebounds'])),
        'opp_drb_pct': _safe_div(100 * float(opp['def_rebounds']), float(opp['def_rebounds'] + team['off_rebounds'])),
        'opp_shot_chances': opp_fga + 0.44 * opp_fta + opp_turnovers,
        'opp_fbp_pct': _safe_div(float(opp['fast_break_points']), opp_points),
        'opp_scp_pct': _safe_div(float(opp['second_chance_points']), opp_points),
        'opp_scp_rtg': _safe_div(float(opp['second_chance_points']), max(1.0, float(opp['off_rebounds']))),
        'opp_pitp_pct': _safe_div(float(opp['points_in_paint']), opp_points),
        'opp_pft_pct': _safe_div(float(opp['points_from_turnover']), opp_points),
        'opp_pft_rtg': _safe_div(float(opp['points_from_turnover']), max(1.0, turnovers)),
    }


def _extract_game_team_stats(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    for item in payload.get('games', []):
        summary = _select_full_game_summary(item)
        if not summary:
            continue

        game = item.get('game', {})
        schedule_key = _to_int(game.get('ScheduleKey') or item.get('schedule_key'))
        if schedule_key is None:
            continue

        home = _summary_side(
            summary,
            'Home',
            score_total=game.get('HomeTeamScore'),
            schedule_key=schedule_key,
        )
        away = _summary_side(
            summary,
            'Away',
            score_total=game.get('AwayTeamScore'),
            schedule_key=schedule_key,
        )
        if home['team_id'] is None or away['team_id'] is None:
            continue

        rows.append(
            _build_game_team_stat_row(
                schedule_key=schedule_key,
                game=game,
                team=home,
                opp=away,
                is_home=True,
            )
        )
        rows.append(
            _build_game_team_stat_row(
                schedule_key=schedule_key,
                game=game,
                team=away,
                opp=home,
                is_home=False,
            )
        )

    return rows


def _validate_game_team_points(
    payload: dict[str, Any],
    rows: list[dict[str, Any]],
) -> dict[str, int]:
    """入力スコア・シュート式・変換後 points の一致を検証する。"""
    row_by_key: dict[tuple[int, bool], dict[str, Any]] = {}
    duplicate_transformed_rows = 0
    for row in rows:
        key = (int(row['schedule_key']), bool(row['is_home']))
        if key in row_by_key:
            duplicate_transformed_rows += 1
        row_by_key[key] = row

    audited_team_rows = 0
    score_available_rows = 0
    score_missing_rows = 0
    score_shot_mismatch_rows = 0
    transformed_score_mismatch_rows = 0
    transformed_shot_mismatch_rows = 0
    missing_transformed_rows = 0
    expected_keys: set[tuple[int, bool]] = set()

    for item in payload.get('games', []):
        summary = _select_full_game_summary(item)
        if not summary:
            continue

        game = item.get('game', {})
        schedule_key = _to_int(game.get('ScheduleKey') or item.get('schedule_key'))
        if schedule_key is None:
            continue

        for prefix, is_home in (('Home', True), ('Away', False)):
            if summary.get(f'{prefix}TeamID') is None:
                continue

            audited_team_rows += 1
            key = (schedule_key, is_home)
            expected_keys.add(key)
            score_points = _to_int(game.get(f'{prefix}TeamScore'))
            shot_points = (
                2 * (_to_int(summary.get(f'{prefix}TeamPT2M')) or 0)
                + 3 * (_to_int(summary.get(f'{prefix}TeamPT3M')) or 0)
                + (_to_int(summary.get(f'{prefix}TeamFTM')) or 0)
            )

            if score_points is None:
                score_missing_rows += 1
            else:
                score_available_rows += 1
                if score_points != shot_points:
                    score_shot_mismatch_rows += 1

            transformed = row_by_key.get(key)
            if transformed is None:
                missing_transformed_rows += 1
                continue

            transformed_points = _to_int(transformed.get('points'))
            if score_points is not None:
                if transformed_points != score_points:
                    transformed_score_mismatch_rows += 1

            if transformed_points != shot_points:
                transformed_shot_mismatch_rows += 1

    unexpected_transformed_rows = len(set(row_by_key) - expected_keys)
    result = {
        'audited_team_rows': audited_team_rows,
        'score_available_rows': score_available_rows,
        'score_missing_rows': score_missing_rows,
        'score_shot_mismatch_rows': score_shot_mismatch_rows,
        'transformed_score_mismatch_rows': transformed_score_mismatch_rows,
        'transformed_shot_mismatch_rows': transformed_shot_mismatch_rows,
        'missing_transformed_rows': missing_transformed_rows,
        'unexpected_transformed_rows': unexpected_transformed_rows,
        'duplicate_transformed_rows': duplicate_transformed_rows,
    }
    invalid_keys = (
        'score_shot_mismatch_rows',
        'transformed_score_mismatch_rows',
        'transformed_shot_mismatch_rows',
        'missing_transformed_rows',
        'unexpected_transformed_rows',
        'duplicate_transformed_rows',
    )
    failures = {key: result[key] for key in invalid_keys if result[key] != 0}
    if failures:
        details = ' '.join(f'{key}={value}' for key, value in failures.items())
        raise ValueError(f'game_team_stats points validation failed: {details}')
    return result


def _latest_games_json(base_dir: Path) -> Path:
    candidates = sorted(base_dir.glob('games_*.json'), key=lambda p: p.stat().st_mtime)
    if not candidates:
        raise FileNotFoundError(f'No games JSON found in: {base_dir}')
    return candidates[-1]


def _extract_teams(payload: dict[str, Any]) -> list[dict[str, Any]]:
    team_map: dict[str, dict[str, Any]] = {}

    for item in payload.get('games', []):
        game = item.get('game', {})
        home_id = game.get('HomeTeamID')
        away_id = game.get('AwayTeamID')

        if home_id:
            team_map[str(home_id)] = {
                'team_id': str(home_id),
                'team_name_j': game.get('HomeTeamNameJ') or '',
                'team_name_e': game.get('HomeTeamNameE'),
                'team_short_name_j': game.get('HomeTeamShortNameJ'),
                'team_short_name_e': game.get('HomeTeamShortNameE'),
            }

        if away_id:
            team_map[str(away_id)] = {
                'team_id': str(away_id),
                'team_name_j': game.get('AwayTeamNameJ') or '',
                'team_name_e': game.get('AwayTeamNameE'),
                'team_short_name_j': game.get('AwayTeamShortNameJ'),
                'team_short_name_e': game.get('AwayTeamShortNameE'),
            }

    return list(team_map.values())


def _extract_games(payload: dict[str, Any]) -> list[dict[str, Any]]:
    season = payload['season']
    rows: list[dict[str, Any]] = []

    for item in payload.get('games', []):
        game = item.get('game', {})
        schedule_key = game.get('ScheduleKey') or item.get('schedule_key')
        if schedule_key is None:
            continue

        game_datetime_unix = _to_int_or_none(game.get('GameDateTime'))
        if game_datetime_unix is None:
            continue

        home_team_id = _resolve_team_id_from_game(game, 'Home')
        away_team_id = _resolve_team_id_from_game(game, 'Away')
        if home_team_id is None or away_team_id is None:
            continue

        convention_name_j = (
            _normalize_optional_text(game.get('ConventionNameJ'))
            or _normalize_optional_text(game.get('ConventionTitleJ'))
            or season
        )
        convention_key = _normalize_optional_text(game.get('ConventionKey')) or f'fallback_{season}'
        max_period = _to_int_or_none(game.get('MaxPeriod'))
        if max_period is None:
            max_period = _to_int_or_none(game.get('GameCurrentPeriod')) or 4

        code = _to_int(game.get('Code'))
        if code is None:
            code = _to_int(schedule_key)

        rows.append(
            {
                'schedule_key': _to_int(schedule_key),
                'season': season,
                'code': code,
                'convention_key': convention_key,
                'convention_name_j': convention_name_j,
                'convention_name_e': game.get('ConventionNameE'),
                'year': _season_year_from_date(_unix_to_jst_date(game_datetime_unix)),
                'setu': game.get('Setu'),
                'game_type': _game_type(_to_int(game.get('Setu'))),
                'max_period': max_period,
                'game_current_period': _to_int(game.get('GameCurrentPeriod')),
                'game_datetime_unix': game_datetime_unix,
                'game_datetime': _unix_to_jst_str(game_datetime_unix),
                'game_date': _unix_to_jst_date(game_datetime_unix),
                'stadium_cd': game.get('StadiumCD'),
                'stadium_name_j': game.get('StadiumNameJ'),
                'stadium_name_e': game.get('StadiumNameE'),
                'attendance': _to_int(game.get('Attendance')),
                'game_ended_flg': bool(game.get('GameEndedFlg')),
                'record_fixed_flg': bool(game.get('RecordFixedFlg')),
                'boxscore_exists_flg': bool(game.get('BoxscoreExistsFlg')),
                'play_by_play_exists_flg': bool(game.get('PlayByPlayExistsFlg')),
                'home_team_id': home_team_id,
                'away_team_id': away_team_id,
                'home_team_score_q1': _to_int(game.get('HomeTeamScore01')),
                'home_team_score_q2': _to_int(game.get('HomeTeamScore02')),
                'home_team_score_q3': _to_int(game.get('HomeTeamScore03')),
                'home_team_score_q4': _to_int(game.get('HomeTeamScore04')),
                'home_team_score_q5': _to_int(game.get('HomeTeamScore05')),
                'home_team_score_total': _to_int(game.get('HomeTeamScore')),
                'away_team_score_q1': _to_int(game.get('AwayTeamScore01')),
                'away_team_score_q2': _to_int(game.get('AwayTeamScore02')),
                'away_team_score_q3': _to_int(game.get('AwayTeamScore03')),
                'away_team_score_q4': _to_int(game.get('AwayTeamScore04')),
                'away_team_score_q5': _to_int(game.get('AwayTeamScore05')),
                'away_team_score_total': _to_int(game.get('AwayTeamScore')),
                'referee_id': _to_int(game.get('RefereeID')),
                'referee_name_j': game.get('RefereeNameJ'),
                'sub_referee_id_1': _to_int(game.get('SubRefereeID1')),
                'sub_referee_name_j_1': game.get('SubRefereeNameJ1'),
                'sub_referee_id_2': _to_int(game.get('SubRefereeID2')),
                'sub_referee_name_j_2': game.get('SubRefereeNameJ2'),
                'source_tab': _normalize_source_tab(item.get('source_tab')),
            }
        )

    return rows


def _extract_play_by_play(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    for item in payload.get('games', []):
        schedule_key = _to_int(item.get('schedule_key'))
        if schedule_key is None:
            game = item.get('game', {})
            schedule_key = _to_int(game.get('ScheduleKey'))
        if schedule_key is None:
            continue

        for play in item.get('play_by_plays', []):
            sequence_no = _to_int(play.get('No'))
            if sequence_no is None:
                continue

            rows.append(
                {
                    'schedule_key': schedule_key,
                    'sequence_no': sequence_no,
                    'code': _to_int(play.get('Code')),
                    'period': _to_int(play.get('Period')),
                    'rest_time': play.get('RestTime') or '',
                    'score': play.get('Score') or '',
                    'action_cd1': _to_int(play.get('ActionCD1')),
                    'action_cd2': _to_int(play.get('ActionCD2')),
                    'action_cd3': _to_int(play.get('ActionCD3')),
                    'area_cd': _to_int(play.get('AreaCD')),
                    'team_id': str(play.get('TeamID')) if play.get('TeamID') is not None else None,
                    'team_name_j': play.get('TeamNameJ'),
                    'player_id': str(play.get('PlayerID1')) if play.get('PlayerID1') is not None else None,
                    'player_no': play.get('PlayerNo1'),
                    'player_name_j': play.get('PlayerNameJ1') or '',
                    'home_away': _to_int(play.get('HomeAway')),
                    'side': play.get('Side'),
                    'success': _to_int(play.get('Success')),
                    'x': _to_float(play.get('X')),
                    'y': _to_float(play.get('Y')),
                    'play_text': play.get('PlayText') or '',
                    'period_end_row_flg': bool(play.get('PeriodEndRowFlg')),
                    'game_end_row_flg': bool(play.get('GameEndRowFlg')),
                    'record_datetime_raw': play.get('RecordDateTime') or '',
                    'record_edit_datetime_raw': play.get('RecordEditDateTime'),
                }
            )

    return rows


def _extract_players(payload: dict[str, Any], player_id_map: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Extract unique players with their most recent team and jersey number.

    player_id_map: {old_player_id: player_id}。渡すと旧IDを新IDに読み替える。
    """
    player_map: dict[str, dict[str, Any]] = {}

    for item in payload.get('games', []):
        home_boxscores = item.get('home_boxscores', [])
        away_boxscores = item.get('away_boxscores', [])

        for boxscore in home_boxscores + away_boxscores:
            # PeriodCategory=18 に混入するコーチ等の非選手行も除外する
            if not is_player_total_boxscore(boxscore):
                continue

            player_id = str(boxscore.get('PlayerID')) if boxscore.get('PlayerID') is not None else None
            if not player_id:
                continue

            # ID読み替え: 旧IDが来た場合は新IDへ変換する
            if player_id_map:
                player_id = player_id_map.get(player_id, player_id)

            team_id = str(boxscore.get('TeamID'))
            jersey_number = str(boxscore.get('PlayerNo', ''))
            player_name_j = boxscore.get('PlayerNameJ', '')
            player_name_e = boxscore.get('PlayerNameE', '')
            player_map[player_id] = {
                'player_id': player_id,
                'player_name_j': player_name_j,
                'player_name_e': player_name_e,
                'last_seen_team_id': team_id,
                'last_seen_jersey_number': jersey_number,
            }

    return list(player_map.values())


def _extract_player_game_stats(payload: dict[str, Any], player_id_map: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Extract real-player game totals from PeriodCategory=18 BoxScores.

    player_id_map: {old_player_id: player_id}。渡すと旧IDを新IDに読み替える。
    """
    rows: list[dict[str, Any]] = []

    for item in payload.get('games', []):
        schedule_key = _to_int(item.get('schedule_key'))
        if schedule_key is None:
            game = item.get('game', {})
            schedule_key = _to_int(game.get('ScheduleKey'))
        if schedule_key is None:
            continue

        home_boxscores = item.get('home_boxscores', [])
        away_boxscores = item.get('away_boxscores', [])

        for boxscore in home_boxscores + away_boxscores:
            # PeriodCategory=18 に混入するコーチ等の非選手行も除外する
            if not is_player_total_boxscore(boxscore):
                continue

            player_id = str(boxscore.get('PlayerID')) if boxscore.get('PlayerID') is not None else None
            if not player_id:
                continue

            # ID読み替え: 旧IDが来た場合は新IDへ変換する
            if player_id_map:
                player_id = player_id_map.get(player_id, player_id)

            team_id = str(boxscore.get('TeamID'))
            jersey_number = str(boxscore.get('PlayerNo', ''))

            # Calculate percentages
            fg2m = _to_int(boxscore.get('PT2M')) or 0
            fg2a = _to_int(boxscore.get('PT2A')) or 0
            fg3m = _to_int(boxscore.get('PT3M')) or 0
            fg3a = _to_int(boxscore.get('PT3A')) or 0
            ftm = _to_int(boxscore.get('FTM')) or 0
            fta = _to_int(boxscore.get('FTA')) or 0

            fgm = fg2m + fg3m
            fga = fg2a + fg3a
            fg_pct = round(fgm / fga, 4) if fga > 0 else None
            fg2_pct = round(fg2m / fg2a, 4) if fg2a > 0 else None
            fg3_pct = round(fg3m / fg3a, 4) if fg3a > 0 else None
            ft_pct = round(ftm / fta, 4) if fta > 0 else None

            rows.append(
                {
                    'schedule_key': schedule_key,
                    'player_id': player_id,
                    'team_id': team_id,
                    'jersey_number': jersey_number,
                    'is_starter': bool(boxscore.get('StartingFlg')),
                    'is_playing': bool(boxscore.get('PlayingFlg')),
                    'play_time': boxscore.get('PlayTime'),
                    'points': _to_int(boxscore.get('Point')),
                    'fgm': fgm,
                    'fga': fga,
                    'fg_pct': fg_pct,
                    'fg2m': fg2m,
                    'fg2a': fg2a,
                    'fg2_pct': fg2_pct,
                    'fg3m': fg3m,
                    'fg3a': fg3a,
                    'fg3_pct': fg3_pct,
                    'ftm': ftm,
                    'fta': fta,
                    'ft_pct': ft_pct,
                    'off_rebounds': _to_int(boxscore.get('RB_OFF')),
                    'def_rebounds': _to_int(boxscore.get('RB_DEF')),
                    'total_rebounds': _to_int(boxscore.get('RB_TOT')),
                    'assists': _to_int(boxscore.get('AS')),
                    'turnovers': _to_int(boxscore.get('TO')),
                    'steals': _to_int(boxscore.get('ST')),
                    'blocks': _to_int(boxscore.get('BS')),
                    'blocks_received': _to_int(boxscore.get('BSON')),
                    'fouls': _to_int(boxscore.get('FOUL')),
                    'fouls_drawn': _to_int(boxscore.get('FOULON')),
                    'fast_break_points': _to_int(boxscore.get('PTFB')),
                    'points_in_paint': _to_int(boxscore.get('PT2IN')),
                    'second_chance_points': _to_int(boxscore.get('PT2ND')),
                    'efficiency': _to_int(boxscore.get('EFF')),
                    'plus_minus': _to_int(boxscore.get('PLUSMINUS')),
                    'ast_to_ratio': _to_float(boxscore.get('AST_TO')),
                    'efg_pct': _to_float(boxscore.get('EFG')),
                    'ts_pct': _to_float(boxscore.get('TS')),
                    'usg_pct': _to_float(boxscore.get('USG')),
                }
            )

    return rows


def _validate_unique_keys(
    rows: list[dict[str, Any]],
    key_fields: tuple[str, ...],
    table_name: str,
) -> int:
    keys = [tuple(row[field] for field in key_fields) for row in rows]
    duplicate_count = len(keys) - len(set(keys))
    if duplicate_count:
        raise ValueError(f'{table_name} has {duplicate_count} duplicate conflict keys')
    return duplicate_count


def run(
    input_path: Path,
    dry_run: bool = False,
    with_play_by_play: bool = False,
    include_player_id_map: bool = False,
) -> None:
    payload = json.loads(input_path.read_text(encoding='utf-8'))
    player_id_map = fetch_player_id_map() if include_player_id_map or not dry_run else {}
    if player_id_map:
        print(f'player_id_map: {len(player_id_map)} 件読み込み済み')

    teams = _extract_teams(payload)
    games = _extract_games(payload)
    game_team_stats = _extract_game_team_stats(payload)
    points_validation = _validate_game_team_points(payload, game_team_stats)
    players = _extract_players(payload, player_id_map=player_id_map or None)
    player_game_stats = _extract_player_game_stats(payload, player_id_map=player_id_map or None)
    play_by_play = _extract_play_by_play(payload) if with_play_by_play else []
    duplicate_counts = {
        'games': _validate_unique_keys(games, ('schedule_key',), 'games'),
        'game_team_stats': _validate_unique_keys(
            game_team_stats, ('schedule_key', 'team_id'), 'game_team_stats'
        ),
        'players': _validate_unique_keys(players, ('player_id',), 'players'),
        'player_game_stats': _validate_unique_keys(
            player_game_stats, ('schedule_key', 'player_id'), 'player_game_stats'
        ),
    }

    print(f'input={input_path}')
    print(
        f'teams={len(teams)} games={len(games)} '
        f'game_team_stats={len(game_team_stats)} '
        f'players={len(players)} player_game_stats={len(player_game_stats)} '
        f'play_by_play={len(play_by_play)}'
    )
    print(f'with_play_by_play={with_play_by_play}')
    print('duplicate_conflict_keys: ' + ' '.join(
        f'{table}={count}' for table, count in duplicate_counts.items()
    ))
    print(
        'points_validation: '
        + ' '.join(f'{key}={value}' for key, value in points_validation.items())
    )

    if dry_run:
        print('dry-run mode: skip upsert')
        return

    upsert_teams(teams)
    upsert_games(games)
    upsert_game_team_stats(game_team_stats)
    upsert_players(players)
    upsert_player_game_stats(player_game_stats)
    if with_play_by_play:
        upsert_play_by_play(play_by_play)
    print('upsert completed')


def main() -> None:
    parser = argparse.ArgumentParser(description='UPSERT opening-week game JSON to Supabase')
    parser.add_argument('--input', type=str, default='', help='Path to games_***_opening_week.json')
    parser.add_argument('--dry-run', action='store_true', help='Validate transform without DB upsert')
    parser.add_argument(
        '--with-player-id-map',
        action='store_true',
        help='Read player_id_map and include ID normalization in a dry-run. Requires --dry-run.',
    )
    parser.add_argument(
        '--with-play-by-play',
        action='store_true',
        help='play_by_play テーブルも upsert する（データ量大・運用上非推奨のためデフォルト無効）',
    )
    args = parser.parse_args()
    if args.with_player_id_map and not args.dry_run:
        parser.error('--with-player-id-map は --dry-run と併用してください')

    data_dir = SCRAPER_ROOT / 'data'
    input_path = Path(args.input) if args.input else _latest_games_json(data_dir)
    run(
        input_path=input_path,
        dry_run=args.dry_run,
        with_play_by_play=args.with_play_by_play,
        include_player_id_map=args.with_player_id_map,
    )


if __name__ == '__main__':
    main()
