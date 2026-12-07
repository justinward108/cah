"""Per-channel Cards Against Humanity game state machine (isolated per guild)."""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from .database import CardDatabase


class GameError(Exception):
    """Raised when an invalid gameplay action is attempted."""


@dataclass
class PlayerState:
    player_id: int
    display_name: str
    hand: list[str] = field(default_factory=list)
    score: int = 0


@dataclass
class RoundResult:
    winner_id: int
    winner_name: str
    black_card: str
    winning_white_card: str
    winner_score: int
    game_winner_id: int | None
    scoreboard: list[tuple[str, int]]


class GameSession:
    """Manages one CAH game inside a single Discord channel (scoped to its guild)."""

    def __init__(
        self,
        guild_id: int,
        channel_id: int,
        db: CardDatabase,
        hand_size: int = 7,
        timer_seconds: int = 15,
        points_to_win: int = 7,
    ) -> None:
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.db = db
        self.hand_size = hand_size
        self.timer_seconds = timer_seconds
        self.points_to_win = points_to_win

        self.active: bool = False
        self.phase: str = "lobby"  # lobby | submitting | judging | between_rounds
        self.round_number: int = 0
        self.players: dict[int, PlayerState] = {}
        self.player_order: list[int] = []
        self.czar_index: int = -1
        self.card_czar_id: int | None = None
        self.black_card: str | None = None
        self.submissions: dict[int, str] = {}
        self.judging_order: list[tuple[int, str]] = []

        self._black_deck: list[str] = []
        self._white_deck: list[str] = []

    def _refill_deck(self, card_type: str) -> list[str]:
        cards = self.db.fetch_cards(self.guild_id, card_type, enabled_only=True)
        if not cards:
            raise GameError(
                f"No enabled {card_type} cards are available in this server. "
                "Use /filterpacks or /addcards to enable some cards."
            )
        random.shuffle(cards)
        return cards

    def _draw_black(self) -> str:
        if not self._black_deck:
            self._black_deck = self._refill_deck("black")
        return self._black_deck.pop()

    def _draw_white(self) -> str:
        if not self._white_deck:
            self._white_deck = self._refill_deck("white")
        return self._white_deck.pop()

    def deal_to_player(self, player_id: int) -> None:
        player = self.players[player_id]
        while len(player.hand) < self.hand_size:
            player.hand.append(self._draw_white())

    def join(self, player_id: int, display_name: str) -> PlayerState:
        if player_id in self.players:
            raise GameError("You are already in this game.")
        self.db.ensure_player(self.guild_id, player_id, display_name)
        state = PlayerState(player_id=player_id, display_name=display_name)
        self.players[player_id] = state
        self.player_order.append(player_id)
        if self.active:
            self.deal_to_player(player_id)
        return state

    def leave(self, player_id: int) -> bool:
        if player_id not in self.players:
            return False
        del self.players[player_id]
        self.player_order = [pid for pid in self.player_order if pid != player_id]
        self.submissions.pop(player_id, None)
        if self.active and len(self.players) < 2:
            self.end_game(record_stats=False)
        return True

    def start_game(self, points_to_win: int | None = None) -> str:
        if self.active:
            raise GameError("A game is already running in this channel.")
        if len(self.players) < 2:
            raise GameError("At least 2 players must `/join` before starting.")
        if points_to_win is not None:
            self.points_to_win = max(1, min(50, points_to_win))

        self._black_deck = self._refill_deck("black")
        self._white_deck = self._refill_deck("white")
        self.active = True
        self.round_number = 0
        self.czar_index = -1
        for pid in self.player_order:
            self.players[pid].score = 0
            self.players[pid].hand.clear()
            self.deal_to_player(pid)
        return self.start_round()

    def start_round(self) -> str:
        if not self.active:
            raise GameError("No active game in this channel.")
        if len(self.player_order) < 2:
            self.end_game(record_stats=False)
            raise GameError("Not enough players left to continue. Game ended.")

        self.round_number += 1
        self.czar_index = (self.czar_index + 1) % len(self.player_order)
        self.card_czar_id = self.player_order[self.czar_index]
        self.black_card = self._draw_black()
        self.submissions.clear()
        self.judging_order.clear()
        for pid in self.player_order:
            self.deal_to_player(pid)
        self.phase = "submitting"
        return self.black_card

    def expected_submitters(self) -> list[int]:
        return [pid for pid in self.player_order if pid != self.card_czar_id]

    def submit_card(self, player_id: int, card_index: int) -> tuple[str, bool]:
        if not self.active or self.phase != "submitting":
            raise GameError("Not currently accepting card submissions.")
        if player_id not in self.players:
            raise GameError("You are not in this game. Use `/join` first.")
        if player_id == self.card_czar_id:
            raise GameError("You are the Card Czar this round — you judge instead of playing a card.")
        if player_id in self.submissions:
            raise GameError("You already submitted a card for this round.")

        hand = self.players[player_id].hand
        if card_index < 0 or card_index >= len(hand):
            raise GameError("Invalid card selection.")

        card_text = hand.pop(card_index)
        self.submissions[player_id] = card_text

        all_in = all(pid in self.submissions for pid in self.expected_submitters())
        if all_in:
            self.begin_judging()
        return card_text, all_in

    def begin_judging(self) -> list[tuple[int, str]]:
        if not self.active or self.phase != "submitting":
            raise GameError("Cannot enter judging right now.")
        if not self.submissions:
            raise GameError("No cards have been submitted yet.")
        items = list(self.submissions.items())
        random.shuffle(items)
        self.judging_order = items
        self.phase = "judging"
        return list(self.judging_order)

    def pick_winner(self, czar_id: int, choice_index: int) -> RoundResult:
        if not self.active or self.phase != "judging":
            raise GameError("The round is not in the judging phase.")
        if czar_id != self.card_czar_id:
            raise GameError("Only the Card Czar can pick the winning card.")
        if choice_index < 0 or choice_index >= len(self.judging_order):
            raise GameError("Invalid choice.")

        winner_id, winning_card = self.judging_order[choice_index]
        winner = self.players.get(winner_id)
        winner_name = winner.display_name if winner else str(winner_id)
        if winner is not None:
            winner.score += 1
            winner_score = winner.score
        else:
            winner_score = 1

        black = self.black_card or ""
        self.db.record_round_win(self.guild_id, winner_id, winner_name, black, winning_card)

        game_winner_id: int | None = None
        if winner_score >= self.points_to_win:
            game_winner_id = winner_id
            self.db.record_game_complete(self.guild_id, list(self.players.keys()), winner_id)
            self.active = False
            self.phase = "lobby"
        else:
            self.phase = "between_rounds"

        return RoundResult(
            winner_id=winner_id,
            winner_name=winner_name,
            black_card=black,
            winning_white_card=winning_card,
            winner_score=winner_score,
            game_winner_id=game_winner_id,
            scoreboard=self.scoreboard(),
        )

    def scoreboard(self) -> list[tuple[str, int]]:
        return sorted(
            ((p.display_name, p.score) for p in self.players.values()),
            key=lambda item: (-item[1], item[0].lower()),
        )

    def end_game(self, record_stats: bool = False) -> None:
        if record_stats and self.players:
            self.db.record_game_complete(self.guild_id, list(self.players.keys()), None)
        self.active = False
        self.phase = "lobby"
        self.black_card = None
        self.card_czar_id = None
        self.submissions.clear()
        self.judging_order.clear()

    def reset(self) -> None:
        self.end_game(record_stats=False)
        self.players.clear()
        self.player_order.clear()
        self.round_number = 0
        self.czar_index = -1


class GameManager:
    """Tracks one GameSession per Discord channel."""

    def __init__(
        self,
        db: CardDatabase,
        default_hand_size: int = 7,
        default_timer_seconds: int = 15,
        default_points_to_win: int = 7,
    ) -> None:
        self.db = db
        self.default_hand_size = default_hand_size
        self.default_timer_seconds = default_timer_seconds
        self.default_points_to_win = default_points_to_win
        self._sessions: dict[int, GameSession] = {}

    def get_or_create(self, guild_id: int, channel_id: int) -> GameSession:
        session = self._sessions.get(channel_id)
        if session is None:
            session = GameSession(
                guild_id=guild_id,
                channel_id=channel_id,
                db=self.db,
                hand_size=self.default_hand_size,
                timer_seconds=self.default_timer_seconds,
                points_to_win=self.default_points_to_win,
            )
            self._sessions[channel_id] = session
        return session

    def get(self, channel_id: int) -> GameSession | None:
        return self._sessions.get(channel_id)

    def remove_member_everywhere(self, player_id: int) -> list[int]:
        affected: list[int] = []
        for channel_id, session in self._sessions.items():
            if session.leave(player_id):
                affected.append(channel_id)
        return affected
