from __future__ import annotations

import unittest

from cah.database import CardDatabase
from cah.engine import GameError, GameManager

GUILD_A = 111111111111111111
GUILD_B = 222222222222222222


class EngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = CardDatabase(":memory:")
        self.manager = GameManager(
            db=self.db,
            default_hand_size=7,
            default_timer_seconds=10,
            default_points_to_win=2,
        )

    def tearDown(self) -> None:
        self.db.close()

    def test_full_game_lifecycle(self) -> None:
        session = self.manager.get_or_create(GUILD_A, 1001)
        session.join(1, "Alice")
        with self.assertRaises(GameError):
            session.start_game()

        session.join(2, "Bob")
        session.join(3, "Charlie")

        black_1 = session.start_game(points_to_win=2)
        self.assertTrue(black_1)
        self.assertTrue(session.active)
        self.assertEqual(session.phase, "submitting")
        self.assertEqual(session.card_czar_id, 1)
        self.assertEqual(len(session.players[2].hand), 7)
        self.assertEqual(len(session.players[3].hand), 7)

        # Card Czar cannot submit
        with self.assertRaises(GameError):
            session.submit_card(1, 0)

        _, all_in_1 = session.submit_card(2, 0)
        self.assertFalse(all_in_1)
        _, all_in_2 = session.submit_card(3, 0)
        self.assertTrue(all_in_2)
        self.assertEqual(session.phase, "judging")
        self.assertEqual(len(session.judging_order), 2)

        # Non-czar cannot judge
        with self.assertRaises(GameError):
            session.pick_winner(2, 0)

        res1 = session.pick_winner(1, 0)
        self.assertIsNone(res1.game_winner_id)
        self.assertEqual(res1.winner_score, 1)
        self.assertEqual(session.phase, "between_rounds")

        # Next round rotates Czar and refills hands
        session.start_round()
        self.assertEqual(session.card_czar_id, 2)
        self.assertEqual(len(session.players[2].hand), 7)
        self.assertEqual(len(session.players[3].hand), 7)

        # Submit for Alice (1) and Charlie (3)
        session.submit_card(1, 0)
        _, all_in = session.submit_card(3, 0)
        self.assertTrue(all_in)

        # Pick the player who already had 1 point if present, or pick index 0
        winner_idx = 0
        for idx, (pid, _) in enumerate(session.judging_order):
            if pid == res1.winner_id:
                winner_idx = idx
                break
        res2 = session.pick_winner(2, winner_idx)
        if res2.winner_id == res1.winner_id:
            self.assertEqual(res2.game_winner_id, res1.winner_id)
            self.assertFalse(session.active)
            self.assertEqual(session.phase, "lobby")
            stats = self.db.get_player_stats(GUILD_A, player_id=res1.winner_id)
            self.assertIsNotNone(stats)
            assert stats is not None
            self.assertEqual(stats.game_wins, 1)
            self.assertEqual(stats.round_wins, 2)
            # Guild B stats remain empty
            self.assertIsNone(self.db.get_player_stats(GUILD_B, player_id=res1.winner_id))

    def test_channels_and_guilds_are_isolated(self) -> None:
        s1 = self.manager.get_or_create(GUILD_A, 1001)
        s2 = self.manager.get_or_create(GUILD_B, 2002)
        s1.join(1, "Alice")
        s1.join(2, "Bob")
        self.assertEqual(len(s1.players), 2)
        self.assertEqual(len(s2.players), 0)

        # Disabling all packs in Guild A does not prevent Guild B from starting a game.
        self.db.set_pack_enabled(GUILD_A, "all", False)
        with self.assertRaises(GameError):
            s1.start_game()

        s2.join(3, "Charlie")
        s2.join(4, "Dana")
        self.assertTrue(s2.start_game())


if __name__ == "__main__":
    unittest.main()
