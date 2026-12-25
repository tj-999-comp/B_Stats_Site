"""公式プロフィールから players.position 欠損を確認し、安全に補完する。"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.db.db import get_client
from scripts.dev.fetch_profile_fields_parallel import fetch_profile


PAGE_SIZE = 500


def _has_text(value: Any) -> bool:
    return value is not None and str(value).strip() != ""


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_players(client: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for offset in range(0, 100_000, PAGE_SIZE):
        response = (
            client.table("players")
            .select("player_id,player_name_j,position,entity_type")
            .eq("entity_type", "player")
            .order("player_id")
            .range(offset, offset + PAGE_SIZE - 1)
            .execute()
        )
        page = response.data or []
        rows.extend(page)
        if len(page) < PAGE_SIZE:
            return rows
    raise RuntimeError("players pagination exceeded the safety limit")


def _fetch_one(player: dict[str, Any], timeout: int) -> dict[str, Any]:
    player_id = str(player["player_id"])
    _, _, _, position, status = fetch_profile(player_id, timeout)
    position_text = str(position).strip() if _has_text(position) else None
    if position_text:
        result = "position_found"
    elif status == "ok":
        result = "page_without_position"
    elif status == "404":
        result = "profile_not_found"
    else:
        result = "fetch_error"
    return {
        "player_id": player_id,
        "player_name_j": player.get("player_name_j"),
        "position_before": player.get("position"),
        "position": position_text,
        "http_status": status,
        "result": result,
    }


def collect_positions(client: Any, *, limit: int | None, workers: int, timeout: int) -> dict[str, Any]:
    players = _load_players(client)
    missing = [row for row in players if not _has_text(row.get("position"))]
    targets = missing[:limit] if limit is not None else missing
    observations: list[dict[str, Any]] = []

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(_fetch_one, player, timeout) for player in targets]
        for future in as_completed(futures):
            observations.append(future.result())

    observations.sort(key=lambda row: str(row["player_id"]))
    result_counts = Counter(row["result"] for row in observations)
    candidates = [
        {
            "player_id": row["player_id"],
            "player_name_j": row["player_name_j"],
            "position": row["position"],
        }
        for row in observations
        if row["position"]
    ]
    return {
        "created_at_utc": _now_utc_iso(),
        "mode": "profile_preview",
        "baseline": {
            "total_player_rows": len(players),
            "position_present_rows": len(players) - len(missing),
            "position_missing_rows": len(missing),
        },
        "requested_rows": len(targets),
        "result_counts": dict(sorted(result_counts.items())),
        "candidate_positions": candidates,
        "observations": observations,
    }


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _position_update(client: Any, player_id: str, value: str | None, expected: str | None) -> int:
    query = client.table("players").update({"position": value}, count="exact").eq("player_id", player_id)
    if expected is None:
        query = query.is_("position", "null")
    else:
        query = query.eq("position", expected)
    response = query.execute()
    updated_rows = response.data or []
    if len(updated_rows) > 1:
        raise RuntimeError(f"unexpected updated row count for player_id={player_id}")
    return len(updated_rows)


def apply_report(client: Any, report_path: Path) -> dict[str, Any]:
    report = json.loads(report_path.read_text(encoding="utf-8"))
    candidates = report.get("candidate_positions") if isinstance(report, dict) else None
    if not isinstance(candidates, list):
        raise RuntimeError("preview report does not contain candidate_positions")
    if any(not isinstance(row, dict) or not _has_text(row.get("position")) for row in candidates):
        raise RuntimeError("preview report contains an invalid position candidate")

    current_players = _load_players(client)
    current_by_id = {str(row["player_id"]): row for row in current_players}
    eligible: list[dict[str, Any]] = []
    skipped_changed: list[str] = []
    for candidate in candidates:
        player_id = str(candidate["player_id"])
        current = current_by_id.get(player_id)
        if current is None:
            raise RuntimeError("a preview candidate no longer exists in players")
        if _has_text(current.get("position")):
            skipped_changed.append(player_id)
            continue
        eligible.append({
            "player_id": player_id,
            "player_name_j": current.get("player_name_j"),
            "position_before": current.get("position"),
            "position_candidate": str(candidate["position"]).strip(),
            "applied": False,
        })

    baseline_missing = sum(not _has_text(row.get("position")) for row in current_players)
    backup_path = report_path.with_name(f"{report_path.stem}_apply_backup.json")
    backup = {
        "created_at_utc": _now_utc_iso(),
        "source_report": str(report_path),
        "total_player_rows_before": len(current_players),
        "position_missing_before": baseline_missing,
        "skipped_already_filled": skipped_changed,
        "rows": eligible,
        "applied_player_ids": [],
        "position_missing_after": None,
    }
    _write_json(backup_path, backup)

    for row in eligible:
        updated = _position_update(
            client,
            row["player_id"],
            row["position_candidate"],
            row["position_before"],
        )
        if updated == 1:
            row["applied"] = True
            backup["applied_player_ids"].append(row["player_id"])
            _write_json(backup_path, backup)

    after_players = _load_players(client)
    after_missing = sum(not _has_text(row.get("position")) for row in after_players)
    expected_missing = baseline_missing - len(backup["applied_player_ids"])
    backup["position_missing_after"] = after_missing
    backup["expected_position_missing_after"] = expected_missing
    backup["count_check_passed"] = after_missing == expected_missing
    _write_json(backup_path, backup)
    if after_missing != expected_missing:
        raise RuntimeError(
            f"post-update count mismatch: expected={expected_missing} actual={after_missing}; "
            f"backup={backup_path}"
        )
    return backup


def rollback_report(client: Any, backup_path: Path) -> dict[str, Any]:
    backup = json.loads(backup_path.read_text(encoding="utf-8"))
    rows = backup.get("rows") if isinstance(backup, dict) else None
    if not isinstance(rows, list):
        raise RuntimeError("backup report does not contain rows")
    rolled_back = 0
    skipped_changed = 0
    for row in rows:
        if not row.get("applied"):
            continue
        updated = _position_update(
            client,
            str(row["player_id"]),
            row.get("position_before"),
            str(row["position_candidate"]),
        )
        if updated == 1:
            rolled_back += 1
        else:
            skipped_changed += 1
    after_players = _load_players(client)
    return {
        "rolled_back_rows": rolled_back,
        "skipped_changed_rows": skipped_changed,
        "position_missing_after": sum(not _has_text(row.get("position")) for row in after_players),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="players.position の欠損を公式プロフィールから補完する")
    parser.add_argument("--limit", type=int, default=None, help="プロフィール確認数の上限")
    parser.add_argument("--workers", type=int, default=3, help="公式プロフィール取得の最大並列数")
    parser.add_argument("--timeout", type=int, default=20)
    parser.add_argument("--output", type=Path, default=None, help="プレビューJSON出力先。既定は/tmp")
    parser.add_argument("--apply-report", type=Path, default=None, help="確認済みプレビューをposition列だけDBへ反映")
    parser.add_argument("--rollback-report", type=Path, default=None, help="適用バックアップからposition列を戻す")
    args = parser.parse_args()

    if args.limit is not None and args.limit < 0:
        parser.error("--limit must be zero or greater")
    if not 1 <= args.workers <= 3:
        parser.error("--workers must be between 1 and 3")
    if args.apply_report and args.rollback_report:
        parser.error("--apply-report and --rollback-report are mutually exclusive")
    if (args.apply_report or args.rollback_report) and args.output:
        parser.error("--output applies to preview mode only")

    client = get_client()
    if args.rollback_report:
        result = rollback_report(client, args.rollback_report)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return
    if args.apply_report:
        result = apply_report(client, args.apply_report)
        print(json.dumps({
            "applied_rows": len(result["applied_player_ids"]),
            "skipped_already_filled": len(result["skipped_already_filled"]),
            "position_missing_before": result["position_missing_before"],
            "position_missing_after": result["position_missing_after"],
            "count_check_passed": result["count_check_passed"],
            "backup": str(args.apply_report.with_name(f"{args.apply_report.stem}_apply_backup.json")),
        }, ensure_ascii=False, sort_keys=True))
        return

    report = collect_positions(client, limit=args.limit, workers=args.workers, timeout=args.timeout)
    output_path = args.output or Path(
        f"/tmp/b_stats_player_positions_preview_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    )
    _write_json(output_path, report)
    print(json.dumps({
        "baseline": report["baseline"],
        "requested_rows": report["requested_rows"],
        "result_counts": report["result_counts"],
        "candidate_positions": len(report["candidate_positions"]),
        "preview_report": str(output_path),
    }, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
