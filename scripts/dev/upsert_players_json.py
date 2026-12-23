"""players.json を players テーブルへ upsert する。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from scripts.db.db import get_client
from scripts.db.db import upsert_players


ALLOWED_KEYS = {
    "player_id",
    "old_player_id",
    "player_name_j",
    "player_name_e",
    "player_slot_category",
    "league_registered_nationality",
    "birthplace",
    "position",
    "last_seen_team_id",
    "last_seen_jersey_number",
    "entity_type",
    "created_at",
    "updated_at",
}


def main() -> None:
    parser = argparse.ArgumentParser(description="players.json を players テーブルへ upsert する")
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("scraper/data/players.json"),
        help="Input players JSON path",
    )
    parser.add_argument("--dry-run", action="store_true", help="入力変換だけ確認し、DBへ接続・書き込みしない")
    parser.add_argument("--limit", type=int, default=None, help="先頭から処理する入力行数")
    args = parser.parse_args()

    if args.limit is not None and args.limit < 0:
        parser.error("--limit must be zero or greater")

    payload = json.loads(args.input.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise RuntimeError(f"Expected list JSON: path={args.input}")

    input_rows = payload[:args.limit] if args.limit is not None else payload

    # ON CONFLICT エラー回避のため player_id で一意化する（後勝ち）
    deduped: dict[str, dict[str, Any]] = {}
    blank_position_count = 0

    for row in input_rows:
        if not isinstance(row, dict):
            continue
        filtered = {k: row.get(k) for k in ALLOWED_KEYS if k in row}
        if "position" in filtered:
            position = filtered["position"]
            position_text = str(position).strip() if position is not None else ""
            if position_text:
                filtered["position"] = position_text
            else:
                filtered.pop("position")
                blank_position_count += 1
        player_id = str(filtered.get("player_id") or "").strip()
        if not player_id:
            continue
        deduped[player_id] = filtered

    rows = list(deduped.values())
    rows_with_position = sum(bool(row.get("position")) for row in rows)
    print(f"input_rows={len(input_rows)} unique_players={len(rows)}")
    print(f"rows_with_position={rows_with_position} rows_without_position={len(rows) - rows_with_position}")
    if blank_position_count:
        print(f"blank_positions_omitted={blank_position_count}")

    if args.dry_run:
        print("dry-run: skipped DB connection, team-reference validation, and upsert")
        return

    client = get_client()
    team_rows = client.table("teams").select("team_id").execute().data or []
    valid_team_ids = {str(r.get("team_id")) for r in team_rows if r.get("team_id") is not None}
    invalid_team_id_count = 0
    for row in rows:
        team_id = row.get("last_seen_team_id")
        if team_id is not None and str(team_id) not in valid_team_ids:
            row["last_seen_team_id"] = None
            invalid_team_id_count += 1

    upsert_players(rows)
    print(f"upserted {len(rows)} players from {args.input}")
    if invalid_team_id_count:
        print(f"normalized invalid last_seen_team_id rows: {invalid_team_id_count}")


if __name__ == "__main__":
    main()
