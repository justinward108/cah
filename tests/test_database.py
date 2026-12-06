from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from cards_against_discord.config import load_settings
from cards_against_discord.database import CardDatabase


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = CardDatabase(":memory:")

    def tearDown(self) -> None:
        self.db.close()

    def test_starter_packs_seeded(self) -> None:
        packs = self.db.list_packs()
        names = {p["pack_name"] for p in packs}
        self.assertIn("Starter Core", names)
        self.assertIn("Discord & Internet", names)
        self.assertGreater(len(self.db.fetch_cards("black")), 50)
        self.assertGreater(len(self.db.fetch_cards("white")), 150)

    def test_add_search_and_remove_card(self) -> None:
        rec = self.db.add_card("Custom Pack", "white", "A suspiciously polite raccoon.")
        self.assertEqual(rec.pack_name, "Custom Pack")
        self.assertEqual(rec.card_type, "white")

        with self.assertRaises(sqlite3.IntegrityError):
            self.db.add_card("Custom Pack", "white", "A suspiciously polite raccoon.")

        matches = self.db.search_cards("polite raccoon")
        self.assertTrue(any(c.card_id == rec.card_id for _, c in matches))

        removed = self.db.remove_card(rec.card_id)
        self.assertIsNotNone(removed)
        self.assertIsNone(self.db.remove_card(rec.card_id))

    def test_filter_packs(self) -> None:
        updated = self.db.set_pack_enabled("all", False)
        self.assertGreater(updated, 0)
        self.assertEqual(self.db.fetch_cards("black", enabled_only=True), [])

        enabled = self.db.set_pack_enabled("Discord & Internet", True)
        self.assertGreater(enabled, 0)
        self.assertGreater(len(self.db.fetch_cards("black", enabled_only=True)), 0)

    def test_player_stats_and_leaderboard(self) -> None:
        self.db.record_round_win(101, "Alice", "Black ____", "White 1")
        self.db.record_round_win(101, "Alice", "Black ____", "White 2")
        self.db.record_round_win(202, "Bob", "Black ____", "White 3")
        self.db.record_game_complete([101, 202], winner_id=101)

        alice = self.db.get_player_stats(player_id=101)
        self.assertIsNotNone(alice)
        assert alice is not None
        self.assertEqual(alice.round_wins, 2)
        self.assertEqual(alice.game_wins, 1)
        self.assertEqual(alice.games_played, 1)

        board = self.db.get_leaderboard(limit=5)
        self.assertEqual(board[0].player_id, 101)
        self.assertEqual(board[1].player_id, 202)

    def test_config_loads_env_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "DISCORD_TOKEN=test-token-123\n"
                "DB_PATH=/opt/cah/data/cah_bot.db\n"
                "DEV_GUILD_ID=999888777\n"
                "POINTS_TO_WIN=5\n",
                encoding="utf-8",
            )
            import os

            saved = {k: os.environ.pop(k, None) for k in ("DISCORD_TOKEN", "DISCORD_BOT_TOKEN", "DB_PATH", "DEV_GUILD_ID", "POINTS_TO_WIN")}
            try:
                settings = load_settings(env_file)
                self.assertEqual(settings.discord_token, "test-token-123")
                self.assertEqual(settings.db_path, Path("/opt/cah/data/cah_bot.db"))
                self.assertEqual(settings.dev_guild_id, 999888777)
                self.assertEqual(settings.points_to_win, 5)
            finally:
                for k, v in saved.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
