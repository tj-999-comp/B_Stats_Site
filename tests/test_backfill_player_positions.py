from __future__ import annotations

import types
import unittest
from unittest.mock import MagicMock, patch

from scripts.dev import backfill_player_positions


class BackfillPlayerPositionsTests(unittest.TestCase):
    @patch.object(backfill_player_positions, "fetch_profile")
    def test_fetch_one_classifies_found_position(self, mock_fetch_profile) -> None:
        mock_fetch_profile.return_value = ("player-1", None, None, " PG/SG ", "ok")

        result = backfill_player_positions._fetch_one(
            {"player_id": "player-1", "player_name_j": "選手", "position": None},
            20,
        )

        self.assertEqual(result["position"], "PG/SG")
        self.assertEqual(result["result"], "position_found")

    @patch.object(backfill_player_positions, "fetch_profile")
    def test_fetch_one_distinguishes_page_without_position(self, mock_fetch_profile) -> None:
        mock_fetch_profile.return_value = ("player-1", "国籍", "出身地", None, "ok")

        result = backfill_player_positions._fetch_one(
            {"player_id": "player-1", "player_name_j": "選手", "position": None},
            20,
        )

        self.assertEqual(result["result"], "page_without_position")
        self.assertIsNone(result["position"])

    def test_position_update_changes_only_position_and_requires_null(self) -> None:
        client = MagicMock()
        query = client.table.return_value.update.return_value
        query.eq.return_value = query
        query.is_.return_value = query
        query.execute.return_value = types.SimpleNamespace(data=[{"player_id": "player-1"}])

        updated = backfill_player_positions._position_update(
            client,
            "player-1",
            "C/PF",
            None,
        )

        self.assertEqual(updated, 1)
        client.table.assert_called_once_with("players")
        client.table.return_value.update.assert_called_once_with({"position": "C/PF"}, count="exact")
        query.eq.assert_called_once_with("player_id", "player-1")
        query.is_.assert_called_once_with("position", "null")


if __name__ == "__main__":
    unittest.main()
