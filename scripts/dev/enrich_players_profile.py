"""players.json の公式プロフィール項目を補完する。"""

from __future__ import annotations

import argparse
import csv
import json
import re
import time
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup

from scripts.db.config import BASE_URL, HEADERS


ROSTER_DETAIL_URL = f'{BASE_URL}/roster_detail/'
PROFILE_HEADERS = {**HEADERS, 'Accept-Encoding': 'gzip, deflate'}

JAPAN_PREFECTURES = (
    '北海道', '青森県', '岩手県', '宮城県', '秋田県', '山形県', '福島県',
    '茨城県', '栃木県', '群馬県', '埼玉県', '千葉県', '東京都', '神奈川県',
    '新潟県', '富山県', '石川県', '福井県', '山梨県', '長野県',
    '岐阜県', '静岡県', '愛知県', '三重県',
    '滋賀県', '京都府', '大阪府', '兵庫県', '奈良県', '和歌山県',
    '鳥取県', '島根県', '岡山県', '広島県', '山口県',
    '徳島県', '香川県', '愛媛県', '高知県',
    '福岡県', '佐賀県', '長崎県', '熊本県', '大分県', '宮崎県', '鹿児島県', '沖縄県',
)

JAPAN_PLACE_HINTS_EN = (
    'japan', 'tokyo', 'hokkaido', 'osaka', 'kyoto', 'fukuoka', 'okinawa',
)


def _norm_text(value: str | None) -> str:
    if value is None:
        return ''
    return ' '.join(value.replace('\u3000', ' ').split())


def _has_text(value: Any) -> bool:
    return bool(_norm_text(str(value)) if value is not None else '')


def _is_index_like(value: str) -> bool:
    return bool(re.fullmatch(r'\d{1,2}\.?', value))


def _extract_from_dt_dd(soup: BeautifulSoup, label: str) -> str | None:
    for dt in soup.find_all('dt'):
        if _norm_text(dt.get_text(' ', strip=True)) != label:
            continue
        dd = dt.find_next_sibling('dd')
        if not dd:
            continue
        value = _norm_text(dd.get_text(' ', strip=True))
        if value:
            return value
    return None


def _extract_from_th_td(soup: BeautifulSoup, label: str) -> str | None:
    for th in soup.find_all('th'):
        if _norm_text(th.get_text(' ', strip=True)) != label:
            continue
        td = th.find_next_sibling('td')
        if not td:
            continue
        value = _norm_text(td.get_text(' ', strip=True))
        if value:
            return value
    return None


def _extract_from_table_column(soup: BeautifulSoup, label: str) -> str | None:
    """列見出しの下に並ぶプロフィール値を、先頭の非空データ行から取得する。"""
    for table in soup.find_all('table'):
        rows = table.find_all('tr')
        for header_index, row in enumerate(rows):
            header_cells = row.find_all(['th', 'td'], recursive=False)
            labels = [_norm_text(cell.get_text(' ', strip=True)) for cell in header_cells]
            if label not in labels:
                continue

            column_index = labels.index(label)
            for data_row in rows[header_index + 1:]:
                cells = data_row.find_all(['th', 'td'], recursive=False)
                if len(cells) <= column_index or not data_row.find_all('td', recursive=False):
                    continue
                value = _norm_text(cells[column_index].get_text(' ', strip=True))
                if value and value not in {'-', '—'}:
                    return value
            break
    return None


def _extract_from_li_strings(soup: BeautifulSoup, label: str) -> str | None:
    for li in soup.find_all('li'):
        strings = [_norm_text(text) for text in li.stripped_strings]
        strings = [text for text in strings if text]
        if label not in strings:
            continue
        label_index = strings.index(label)
        for candidate in strings[label_index + 1:]:
            if _is_index_like(candidate):
                continue
            if candidate == label:
                continue
            return candidate
    return None


def extract_profile_value(soup: BeautifulSoup, label: str) -> str | None:
    for extractor in (
        _extract_from_dt_dd,
        _extract_from_th_td,
        _extract_from_table_column,
        _extract_from_li_strings,
    ):
        value = extractor(soup, label)
        if value:
            return value
    return None


def is_japan_nationality(value: str | None) -> bool:
    normalized = _norm_text(value).lower()
    if not normalized:
        return False
    return '日本' in normalized or 'japan' in normalized or normalized == 'jpn'


def is_japanese_place(value: str | None) -> bool:
    place = _norm_text(value)
    if not place:
        return False

    lower_place = place.lower()
    if '日本' in place:
        return True
    if any(prefecture in place for prefecture in JAPAN_PREFECTURES):
        return True
    if any(hint in lower_place for hint in JAPAN_PLACE_HINTS_EN):
        return True
    if re.search(r'[一-龥ぁ-んァ-ン]', place) and any(token in place for token in ('都', '道', '府', '県')):
        return True
    return False


def infer_player_slot_category(
    league_nationality: str | None,
    birthplace: str | None,
) -> str | None:
    """公式の登録国籍と出身地から、安全に確定できる選手区分だけを返す。"""
    # 帰化選手は出身地が海外でも外国籍選手ではない。
    # 公式の選手区分を直接取得できないため自動判定しない。
    if league_nationality and '帰化' in _norm_text(league_nationality):
        return None

    domestic_registration = is_japan_nationality(league_nationality) or (
        league_nationality is not None
        and 'ユース育成特別枠' in _norm_text(league_nationality)
    )
    if birthplace and is_japanese_place(birthplace) and domestic_registration:
        return '日本人選手'

    if birthplace and not is_japanese_place(birthplace) and league_nationality and not is_japan_nationality(league_nationality):
        return '外国籍選手'

    return None


def enrich_players(
    players: list[dict[str, Any]],
    *,
    player_id_map: dict[str, str] | None = None,
    force: bool = False,
    timeout: int = 30,
    delay: float = 0.2,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """現在のpositionとleague_registered_nationality等を公式プロフィールから補完する。

    player_id_map: {old_player_id: player_id} を渡すと、旧IDの選手は
    新IDでプロフィールページをフェッチする。
    force: False（デフォルト）の場合、必要項目が埋まっている選手はスキップする。
    """
    session = requests.Session()
    target_players = players[:limit] if limit is not None else players

    # force=False のときは未補完項目がある選手のみ対象にする
    if not force:
        to_enrich = [
            p for p in target_players
            if not _has_text(p.get('league_registered_nationality'))
            or not _has_text(p.get('birthplace'))
            or not _has_text(p.get('player_slot_category'))
            or not _has_text(p.get('position'))
        ]
        skipped = len(target_players) - len(to_enrich)
        if skipped:
            print(f'プロフィール設定済みをスキップ: {skipped} 人（--force で全件再取得）')
    else:
        to_enrich = target_players

    total = len(to_enrich)
    print(f'処理対象: {total} 人')

    for index, player in enumerate(to_enrich, start=1):
        player_id = _norm_text(str(player.get('player_id') or ''))
        if not player_id:
            raise RuntimeError(f'player_id is missing: player={player!r}')

        fetch_id = (player_id_map or {}).get(player_id, player_id)
        if fetch_id != player_id:
            print(f'[{index}/{total}] player_id={player_id} => 新IDでフェッチ: {fetch_id}')

        # 503 はサーバー側の一時的なリジェクト。指数バックオフでリトライする
        max_retries = 3
        response = None
        try:
            for attempt in range(max_retries):
                response = session.get(
                    ROSTER_DETAIL_URL,
                    params={'PlayerID': fetch_id},
                    headers=PROFILE_HEADERS,
                    timeout=timeout,
                )
                if response.status_code != 503:
                    break
                wait = 2 ** attempt * 3  # 3s, 6s, 12s
                print(f'[{index}/{total}] player_id={player_id} => 503 リトライ ({attempt + 1}/{max_retries}) {wait}s 待機')
                time.sleep(wait)
        except requests.RequestException as e:
            print(f'[{index}/{total}] player_id={player_id} (fetch_id={fetch_id}) => SKIP (request error: {e})')
            if delay > 0 and index < total:
                time.sleep(delay)
            continue

        if response is None:
            print(f'[{index}/{total}] player_id={player_id} (fetch_id={fetch_id}) => SKIP (empty response)')
            if delay > 0 and index < total:
                time.sleep(delay)
            continue

        if response.status_code == 404:
            print(f'[{index}/{total}] player_id={player_id} (fetch_id={fetch_id}) => SKIP (404 Not Found)')
            if delay > 0 and index < total:
                time.sleep(delay)
            continue
        response.raise_for_status()

        soup = BeautifulSoup(response.text, 'html.parser')
        position = extract_profile_value(soup, 'ポジション')
        league_nationality = extract_profile_value(soup, 'リーグ登録国籍')
        birthplace = extract_profile_value(soup, '出身地')

        # ポジションはプロフィール上の現在値なので、取得できた値で更新する。
        # PG/SG のような複数表記も公式文字列のまま保持する。
        if _has_text(position):
            player['position'] = position

        if not _has_text(player.get('league_registered_nationality')) and _has_text(league_nationality):
            player['league_registered_nationality'] = league_nationality
        if not _has_text(player.get('birthplace')) and _has_text(birthplace):
            player['birthplace'] = birthplace
        player_slot_category = infer_player_slot_category(
            player.get('league_registered_nationality'),
            player.get('birthplace'),
        )
        if not _has_text(player.get('player_slot_category')) and player_slot_category is not None:
            player['player_slot_category'] = player_slot_category

        print(
            f'[{index}/{total}] player_id={player_id} '
            f'position={position!r} league_nationality={league_nationality!r} birthplace={birthplace!r} '
            f'=> player_slot_category={player_slot_category!r}'
        )

        if delay > 0 and index < total:
            time.sleep(delay)

    return players


def load_players(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(payload, list):
        raise RuntimeError(f'Expected list JSON: path={path}')
    for row in payload:
        if not isinstance(row, dict):
            raise RuntimeError(f'Expected list[dict] JSON: path={path}')
    return payload


def load_player_id_map(path: Path) -> dict[str, str]:
    """player_id_map CSV（build_player_id_map.py の出力）から {old_player_id: player_id} を返す。
    status='ok' の行のみ読み込む。
    """
    id_map: dict[str, str] = {}
    with path.open(encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f)
        for row in reader:
            if row.get('status', 'ok').strip() != 'ok':
                continue
            # 旧列名（alias_id / canonical_player_id）との後方互換対応
            old_id = (row.get('old_player_id') or row.get('alias_id') or '').strip()
            new_id = (row.get('player_id') or row.get('canonical_player_id') or '').strip()
            if old_id and new_id:
                id_map[old_id] = new_id
    return id_map


def write_players(path: Path, players: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(players, ensure_ascii=False, indent=2), encoding='utf-8')


def run(
    input_path: Path,
    output_path: Path,
    *,
    timeout: int,
    delay: float,
    limit: int | None,
    player_id_map: dict[str, str] | None = None,
    force: bool = False,
    upsert_to_db: bool = False,
) -> None:
    players = load_players(input_path)
    enriched = enrich_players(
        players,
        player_id_map=player_id_map,
        force=force,
        timeout=timeout,
        delay=delay,
        limit=limit,
    )
    write_players(output_path, enriched)
    print(f'written={output_path} players={len(enriched)}')

    if upsert_to_db:
        from scripts.db.db import upsert_players
        upsert_players(enriched)
        print(f'upserted {len(enriched)} players to DB')


def main() -> None:
    parser = argparse.ArgumentParser(
        description='players.json の現在のposition / league_registered_nationality / birthplace等を補完する'
    )
    parser.add_argument(
        '--input',
        type=Path,
        default=Path('scraper/data/players.json'),
        help='Input players JSON path',
    )
    parser.add_argument(
        '--output',
        type=Path,
        default=None,
        help='Output JSON path (default: overwrite input)',
    )
    parser.add_argument('--timeout', type=int, default=30, help='HTTP timeout seconds')
    parser.add_argument('--delay', type=float, default=0.2, help='Sleep seconds between requests')
    parser.add_argument('--limit', type=int, default=None, help='Process only first N players for test run')
    parser.add_argument('--force', action='store_true',
                        help='プロフィール設定済みの選手も含めて全件再取得する（デフォルト: 未補完のみ処理）')
    parser.add_argument(
        '--id-map',
        type=Path,
        default=None,
        dest='id_map',
        help='player_id_map CSVのパス（build_player_id_map.py の出力）。'
             '旧IDの選手は新IDでプロフィールをフェッチする。',
    )
    parser.add_argument(
        '--upsert',
        action='store_true',
        help='補完後に結果を DB（players テーブル）へ upsert する',
    )
    args = parser.parse_args()

    output_path = args.output or args.input

    player_id_map: dict[str, str] | None = None
    if args.id_map:
        player_id_map = load_player_id_map(args.id_map)
        print(f'player_id_map loaded: {len(player_id_map)} 件 ({args.id_map})')

    run(
        input_path=args.input,
        output_path=output_path,
        timeout=args.timeout,
        delay=args.delay,
        limit=args.limit,
        player_id_map=player_id_map,
        force=args.force,
        upsert_to_db=args.upsert,
    )


if __name__ == '__main__':
    main()
