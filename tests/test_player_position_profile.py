from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup

from scripts.db import db
from scripts.dev import fetch_profile_fields_parallel, upsert_players_json
from scripts.dev.enrich_players_profile import extract_profile_value


class PlayerPositionProfileTests(unittest.TestCase):
    def test_profile_parser_preserves_single_composite_and_unfamiliar_values(self) -> None:
        fixtures = {
            "single": ("<dl><dt>ポジション</dt><dd>PG</dd></dl>", "PG"),
            "composite": ("<dl><dt>ポジション</dt><dd>PG/SG</dd></dl>", "PG/SG"),
            "unfamiliar": ("<dl><dt>ポジション</dt><dd>G・F</dd></dl>", "G・F"),
            "missing": ("<dl><dt>身長</dt><dd>190cm</dd></dl>", None),
            "empty": ("<dl><dt>ポジション</dt><dd>  </dd></dl>", None),
            "official_stats_table": (
                '<table><tr><th>シーズン</th><th>ポジション</th></tr>'
                '<tr><th>SEASON</th><th>PO</th></tr>'
                '<tr><td>2025-26</td><td></td></tr>'
                '<tr><td>2024-25</td><td>C</td></tr></table>',
                "C",
            ),
            "official_composite_table": (
                '<table><tr><th>ポジション</th></tr>'
                '<tr><th>PO</th></tr><tr><td>PG/SG</td></tr></table>',
                "PG/SG",
            ),
            "table_without_position_value": (
                '<table><tr><th>シーズン</th><th>ポジション</th></tr>'
                '<tr><th>SEASON</th><th>PO</th></tr>'
                '<tr><td>2025-26</td><td>-</td></tr></table>',
                None,
            ),
        }

        for case_name, (html, expected) in fixtures.items():
            with self.subTest(case=case_name):
                soup = BeautifulSoup(html, "html.parser")
                self.assertEqual(extract_profile_value(soup, "ポジション"), expected)

    @patch("scripts.dev.fetch_profile_fields_parallel.requests.get")
    def test_fetch_profile_returns_profile_position(self, mock_get) -> None:
        response = mock_get.return_value
        response.status_code = 200
        response.text = "<dl><dt>ポジション</dt><dd>PG/SG</dd></dl>"

        result = fetch_profile_fields_parallel.fetch_profile("player-1", timeout=10)

        self.assertEqual(result, ("player-1", None, None, "PG/SG", "ok"))

    @patch.object(db, "upsert_rows")
    def test_players_upsert_omits_missing_positions_and_preserves_strings(self, mock_upsert) -> None:
        db.upsert_players(
            [
                {"player_id": "single", "position": " PG "},
                {"player_id": "composite", "position": "PG/SG"},
                {"player_id": "unfamiliar", "position": "G・F"},
                {"player_id": "missing"},
                {"player_id": "empty", "position": "  "},
            ]
        )

        self.assertEqual(mock_upsert.call_count, 2)
        rows_without_position = mock_upsert.call_args_list[0].args[1]
        rows_with_position = mock_upsert.call_args_list[1].args[1]
        self.assertEqual(rows_without_position, [{"player_id": "missing"}, {"player_id": "empty"}])
        self.assertEqual(
            rows_with_position,
            [
                {"player_id": "single", "position": "PG"},
                {"player_id": "composite", "position": "PG/SG"},
                {"player_id": "unfamiliar", "position": "G・F"},
            ],
        )

    def test_players_json_dry_run_does_not_connect_or_upsert(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            input_path = Path(temp_dir) / "players.json"
            input_path.write_text(
                json.dumps(
                    [
                        {"player_id": "single", "position": "PG"},
                        {"player_id": "composite", "position": "PG/SG"},
                        {"player_id": "missing"},
                        {"player_id": "empty", "position": " "},
                    ]
                ),
                encoding="utf-8",
            )

            output = io.StringIO()
            with (
                patch.object(
                    sys,
                    "argv",
                    ["upsert_players_json", "--input", str(input_path), "--dry-run"],
                ),
                patch.object(
                    upsert_players_json,
                    "get_client",
                    side_effect=AssertionError("dry-run attempted a DB connection"),
                ),
                patch.object(
                    upsert_players_json,
                    "upsert_players",
                    side_effect=AssertionError("dry-run attempted a DB write"),
                ),
                contextlib.redirect_stdout(output),
            ):
                upsert_players_json.main()

        self.assertIn("unique_players=4", output.getvalue())
        self.assertIn("rows_with_position=2 rows_without_position=2", output.getvalue())
        self.assertIn("blank_positions_omitted=1", output.getvalue())
        self.assertIn("skipped DB connection", output.getvalue())


if __name__ == "__main__":
    unittest.main()
