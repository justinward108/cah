from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from cah.config import load_settings
from cah.database import CardDatabase

GUILD_A = 111111111111111111
GUILD_B = 222222222222222222


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = CardDatabase(":memory:")

    def tearDown(self) -> None:
        self.db.close()

    def test_starter_packs_seeded(self) -> None:
        packs = self.db.list_packs(GUILD_A)
        names = {p["pack_name"] for p in packs}
        self.assertIn("Starter Core", names)
        self.assertIn("Discord & Internet", names)
        self.assertGreater(len(self.db.fetch_cards(GUILD_A, "black")), 50)
        self.assertGreater(len(self.db.fetch_cards(GUILD_A, "white")), 150)

    def test_custom_cards_isolated_per_guild(self) -> None:
        rec = self.db.add_card(GUILD_A, "Custom Pack", "white", "A suspiciously polite raccoon.")
        self.assertEqual(rec.guild_id, GUILD_A)
        self.assertEqual(rec.pack_name, "Custom Pack")

        # Duplicate in same guild fails, but Guild B can add the same card independently.
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.add_card(GUILD_A, "Custom Pack", "white", "A suspiciously polite raccoon.")

        # Guild B cannot see or delete Guild A's custom card.
        self.assertNotIn("A suspiciously polite raccoon.", self.db.fetch_cards(GUILD_B, "white"))
        self.assertIsNone(self.db.remove_card(GUILD_B, rec.card_id))

        # Built-in starter cards cannot be deleted by any guild.
        starter_card = self.db.list_cards(GUILD_A, pack_name="Starter Core", limit=1)[0]
        self.assertIsNone(self.db.remove_card(GUILD_A, starter_card.card_id))

        # Guild A can search and remove its own custom card.
        matches = self.db.search_cards(GUILD_A, "polite raccoon")
        self.assertTrue(any(c.card_id == rec.card_id for _, c in matches))
        self.assertEqual(self.db.search_cards(GUILD_B, "polite raccoon"), [])

        removed = self.db.remove_card(GUILD_A, rec.card_id)
        self.assertIsNotNone(removed)
        self.assertIsNone(self.db.remove_card(GUILD_A, rec.card_id))

    def test_filter_packs_isolated_per_guild(self) -> None:
        updated = self.db.set_pack_enabled(GUILD_A, "all", False)
        self.assertGreater(updated, 0)
        self.assertEqual(self.db.fetch_cards(GUILD_A, "black", enabled_only=True), [])

        # Guild B is completely unaffected by Guild A disabling all packs!
        self.assertGreater(len(self.db.fetch_cards(GUILD_B, "black", enabled_only=True)), 50)

        enabled = self.db.set_pack_enabled(GUILD_A, "Discord & Internet", True)
        self.assertEqual(enabled, 1)
        self.assertGreater(len(self.db.fetch_cards(GUILD_A, "black", enabled_only=True)), 0)

    def test_player_stats_and_leaderboard_isolated_per_guild(self) -> None:
        self.db.record_round_win(GUILD_A, 101, "Alice", "Black ____", "White 1")
        self.db.record_round_win(GUILD_A, 101, "Alice", "Black ____", "White 2")
        self.db.record_round_win(GUILD_A, 202, "Bob", "Black ____", "White 3")
        self.db.record_game_complete(GUILD_A, [101, 202], winner_id=101)

        alice_a = self.db.get_player_stats(GUILD_A, player_id=101)
        self.assertIsNotNone(alice_a)
        assert alice_a is not None
        self.assertEqual(alice_a.round_wins, 2)
        self.assertEqual(alice_a.game_wins, 1)
        self.assertEqual(alice_a.games_played, 1)

        # Guild B has no stats for Alice and an empty leaderboard.
        self.assertIsNone(self.db.get_player_stats(GUILD_B, player_id=101))
        self.assertEqual(self.db.get_leaderboard(GUILD_B, limit=5), [])

        board_a = self.db.get_leaderboard(GUILD_A, limit=5)
        self.assertEqual(board_a[0].player_id, 101)
        self.assertEqual(board_a[1].player_id, 202)

    def test_legacy_database_migrates_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy.db"
            conn = sqlite3.connect(str(db_path))
            conn.executescript(
                """
                CREATE TABLE Cards (
                    card_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pack_name TEXT NOT NULL,
                    card_type TEXT NOT NULL,
                    card_text TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1
                );
                INSERT INTO Cards (pack_name, card_type, card_text, enabled)
                VALUES ('Starter Core', 'white', 'Legacy card.', 1);
                CREATE TABLE WinningCards (
                    combination_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    player_id INTEGER NOT NULL,
                    black_card_text TEXT NOT NULL,
                    white_card_text TEXT NOT NULL,
                    votes INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            conn.close()

            migrated = CardDatabase(db_path)
            try:
                self.assertIn("Legacy card.", migrated.fetch_cards(GUILD_A, "white"))
                rec = migrated.add_card(GUILD_A, "New Pack", "white", "Server A only.")
                self.assertEqual(rec.guild_id, GUILD_A)
                self.assertNotIn("Server A only.", migrated.fetch_cards(GUILD_B, "white"))
            finally:
                migrated.close()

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
