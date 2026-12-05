"""JST基準で1日分の試合データを取得する日次バッチ。"""

from __future__ import annotations

import argparse
import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from scripts.db.config import SEASONS
from scripts.scraping.game_scraper import ScheduleFetchError, output_path_for_date_range, scrape_date_range_games


JST = timezone(timedelta(hours=9))
DETAILS_UNAVAILABLE = 3
_UNAVAILABLE_DETAIL_OUTCOMES = {'missing_game_context', 'empty_game_payload', 'minimal_html_fallback'}
logger = logging.getLogger(__name__)


def resolve_target_date(date_text: str | None) -> date:
    """Resolve the batch date in JST, or return today's JST date."""
    if date_text is not None:
        return date.fromisoformat(date_text)
    return datetime.now(JST).date()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description='JSTの日付を基準にBリーグの1日分の試合データを取得する'
    )
    parser.add_argument(
        '--date',
        metavar='YYYY-MM-DD',
        help='取得対象日。省略時は実行時のJST日付',
    )
    parser.add_argument(
        '--season',
        default=SEASONS[0],
        help=f'シーズン識別子（既定: {SEASONS[0]}）',
    )
    parser.add_argument(
        '--max-retries',
        type=int,
        default=3,
        metavar='N',
        help='game_detail取得時の最大リトライ回数（既定: 3）',
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='取得せず、JST日付・シーズン・保存先だけ確認する',
    )
    return parser


def _write_batch_output(output_path: Path, payload: dict[str, Any]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_file = NamedTemporaryFile(
        mode='w', encoding='utf-8', dir=output_path.parent, delete=False,
    )
    temporary_path = Path(temporary_file.name)
    try:
        with temporary_file:
            json.dump(payload, temporary_file, ensure_ascii=False, indent=2)
        temporary_path.replace(output_path)
    finally:
        temporary_path.unlink(missing_ok=True)


def run_batch(
    *,
    target_date: date,
    season: str,
    max_retries: int,
    dry_run: bool,
) -> int:
    output_path = output_path_for_date_range(season, target_date, target_date)
    summary = {
        'season': season,
        'target_date_jst': target_date.isoformat(),
        'output_path': str(output_path),
        'dry_run': dry_run,
        'include_play_by_play': False,
    }

    if dry_run:
        print(json.dumps(summary, ensure_ascii=False))
        return 0

    logger.info(
        'Starting daily batch: season=%s target_date_jst=%s output=%s',
        season,
        target_date,
        output_path,
    )
    fetch_audit: dict[int, dict[str, Any]] = {}
    try:
        payload = scrape_date_range_games(
            target_date,
            target_date,
            season,
            include_play_by_play=False,
            max_retries=max_retries,
            raise_on_schedule_failure=True,
            fetch_audit=fetch_audit,
        )
    except ScheduleFetchError as exc:
        logger.error('Schedule fetch failed. Output retained: %s (%s)', output_path, exc)
        return 1

    failed_keys = []
    unavailable_keys = []
    pending_details = []
    for game in payload['games']:
        schedule_key = game['schedule_key']
        detail_sections = {
            'summaries': game['summaries'],
            'home_boxscores': game['home_boxscores'],
            'away_boxscores': game['away_boxscores'],
        }
        missing_sections = [
            name
            for name, section in detail_sections.items()
            if not isinstance(section, list) or not section
        ]
        if not missing_sections:
            continue

        audit = fetch_audit.get(schedule_key, {})
        attempts = audit.get('attempts', [])
        outcomes = {attempt['outcome'] for attempt in attempts}
        if outcomes - _UNAVAILABLE_DETAIL_OUTCOMES or (game.get('error') and not outcomes):
            failed_keys.append(schedule_key)
        else:
            unavailable_keys.append(schedule_key)
            pending_details.append({
                'schedule_key': schedule_key,
                'missing_sections': missing_sections,
                'source_tab': game.get('source_tab'),
                'final_reason': audit.get('final_reason'),
                'attempts': [
                    {
                        key: attempt[key]
                        for key in ('tab', 'status_code', 'outcome', 'error', 'retried')
                        if key in attempt
                    }
                    for attempt in attempts
                ],
            })

    if failed_keys or unavailable_keys:
        details_json = json.dumps(pending_details, ensure_ascii=False, separators=(',', ':'))
        if failed_keys:
            logger.error(
                'Daily batch failed: games=%s failed_schedule_keys=%s pending_detail_keys=%s pending_details=%s. No complete JSON was written: %s',
                payload['game_count'],
                failed_keys,
                unavailable_keys,
                details_json,
                output_path,
            )
            return 1

        logger.warning(
            'Daily batch pending: games=%s pending_detail_keys=%s pending_details=%s. No complete JSON was written: %s',
            payload['game_count'],
            unavailable_keys,
            details_json,
            output_path,
        )
        return DETAILS_UNAVAILABLE

    _write_batch_output(output_path, payload)
    logger.info(
        'Daily batch completed: season=%s target_date_jst=%s status=%s games=%s output=%s',
        season,
        target_date,
        'success' if payload['game_count'] else 'no_games',
        payload['game_count'],
        output_path,
    )
    return 0


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    args = build_parser().parse_args()
    if args.max_retries < 1:
        raise SystemExit('--max-retries は 1 以上を指定してください')

    try:
        target_date = resolve_target_date(args.date)
    except ValueError as exc:
        raise SystemExit(f'--date の形式が不正です: {exc}') from exc

    try:
        exit_code = run_batch(
            target_date=target_date,
            season=args.season,
            max_retries=args.max_retries,
            dry_run=args.dry_run,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    raise SystemExit(exit_code)


if __name__ == '__main__':
    main()
