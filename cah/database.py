"""SQLite persistence for cards, pack filters, player stats, and winning combos."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from .starter_deck import STARTER_PACKS

try:
    from thefuzz import fuzz as _thefuzz
except ImportError:  # pragma: no cover - fallback when thefuzz isn't installed
    _thefuzz = None


@dataclass(frozen=True)
class CardRecord:
    card_id: int
    pack_name: str
    card_type: str
    card_text: str
    enabled: bool


@dataclass(frozen=True)
class PlayerStats:
    player_id: int
    username: str
    round_wins: int
    game_wins: int
    games_played: int


class CardDatabase:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        if self.db_path != Path(":memory:"):
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.setup()

    def close(self) -> None:
        self.conn.close()

    def setup(self) -> None:
        with self.conn:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS Cards (
                    card_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pack_name TEXT NOT NULL,
                    card_type TEXT NOT NULL CHECK (card_type IN ('black', 'white')),
                    card_text TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    UNIQUE(pack_name, card_type, card_text)
                );

                CREATE TABLE IF NOT EXISTS Players (
                    player_id INTEGER PRIMARY KEY,
                    username TEXT NOT NULL,
                    wins INTEGER NOT NULL DEFAULT 0,
                    game_wins INTEGER NOT NULL DEFAULT 0,
                    games_played INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS WinningCards (
                    combination_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    player_id INTEGER NOT NULL,
                    black_card_text TEXT NOT NULL,
                    white_card_text TEXT NOT NULL,
                    votes INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (player_id) REFERENCES Players(player_id)
                );
                """
            )
        # Ensure starter packs are seeded once if the database has no cards.
        count = self.conn.execute("SELECT COUNT(*) FROM Cards").fetchone()[0]
        if count == 0:
            self.seed_starter_packs()

    def seed_starter_packs(self) -> int:
        inserted = 0
        with self.conn:
            for pack_name, types in STARTER_PACKS.items():
                for card_type in ("black", "white"):
                    for text in types.get(card_type, []):
                        cur = self.conn.execute(
                            "INSERT OR IGNORE INTO Cards (pack_name, card_type, card_text, enabled) "
                            "VALUES (?, ?, ?, 1)",
                            (pack_name, card_type, text.strip()),
                        )
                        inserted += cur.rowcount
        return inserted

    def add_card(self, pack_name: str, card_type: str, card_text: str) -> CardRecord:
        ct = card_type.strip().lower()
        if ct not in ("black", "white"):
            raise ValueError("card_type must be 'black' or 'white'")
        pack = pack_name.strip()
        text = card_text.strip()
        if not pack or not text:
            raise ValueError("pack_name and card_text cannot be empty")
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO Cards (pack_name, card_type, card_text, enabled) VALUES (?, ?, ?, 1)",
                (pack, ct, text),
            )
        return CardRecord(
            card_id=int(cur.lastrowid),
            pack_name=pack,
            card_type=ct,
            card_text=text,
            enabled=True,
        )

    def remove_card(self, card_id: int) -> CardRecord | None:
        row = self.conn.execute(
            "SELECT card_id, pack_name, card_type, card_text, enabled FROM Cards WHERE card_id = ?",
            (card_id,),
        ).fetchone()
        if row is None:
            return None
        with self.conn:
            self.conn.execute("DELETE FROM Cards WHERE card_id = ?", (card_id,))
        return self._row_to_card(row)

    def list_packs(self) -> list[dict[str, object]]:
        rows = self.conn.execute(
            """
            SELECT
                pack_name,
                SUM(CASE WHEN card_type = 'black' THEN 1 ELSE 0 END) AS black_count,
                SUM(CASE WHEN card_type = 'white' THEN 1 ELSE 0 END) AS white_count,
                SUM(CASE WHEN enabled = 1 THEN 1 ELSE 0 END) AS enabled_count,
                COUNT(*) AS total_count
            FROM Cards
            GROUP BY pack_name
            ORDER BY pack_name COLLATE NOCASE
            """
        ).fetchall()
        return [
            {
                "pack_name": row["pack_name"],
                "black_count": row["black_count"],
                "white_count": row["white_count"],
                "enabled": row["enabled_count"] > 0,
                "total_count": row["total_count"],
            }
            for row in rows
        ]

    def set_pack_enabled(self, pack_name: str, enabled: bool) -> int:
        flag = 1 if enabled else 0
        with self.conn:
            if pack_name.strip().lower() == "all":
                cur = self.conn.execute("UPDATE Cards SET enabled = ?", (flag,))
            else:
                cur = self.conn.execute(
                    "UPDATE Cards SET enabled = ? WHERE LOWER(pack_name) = LOWER(?)",
                    (flag, pack_name.strip()),
                )
        return cur.rowcount

    def fetch_cards(
        self,
        card_type: str,
        pack_name: str | None = None,
        enabled_only: bool = True,
    ) -> list[str]:
        query = "SELECT card_text FROM Cards WHERE card_type = ?"
        params: list[object] = [card_type.lower()]
        if pack_name:
            query += " AND LOWER(pack_name) = LOWER(?)"
            params.append(pack_name.strip())
        if enabled_only:
            query += " AND enabled = 1"
        rows = self.conn.execute(query, params).fetchall()
        return [str(r["card_text"]) for r in rows]

    def list_cards(
        self,
        pack_name: str | None = None,
        card_type: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[CardRecord]:
        query = "SELECT card_id, pack_name, card_type, card_text, enabled FROM Cards WHERE 1=1"
        params: list[object] = []
        if pack_name:
            query += " AND LOWER(pack_name) = LOWER(?)"
            params.append(pack_name.strip())
        if card_type:
            query += " AND card_type = ?"
            params.append(card_type.strip().lower())
        query += " ORDER BY card_id ASC LIMIT ? OFFSET ?"
        params.extend([max(1, min(100, limit)), max(0, offset)])
        rows = self.conn.execute(query, params).fetchall()
        return [self._row_to_card(r) for r in rows]

    def search_cards(self, search_term: str, limit: int = 20) -> list[tuple[int, CardRecord]]:
        needle = search_term.strip().lower()
        if not needle:
            return []
        rows = self.conn.execute(
            "SELECT card_id, pack_name, card_type, card_text, enabled FROM Cards"
        ).fetchall()
        matches: list[tuple[int, CardRecord]] = []
        for row in rows:
            haystack = str(row["card_text"]).lower()
            if _thefuzz is not None:
                score = int(_thefuzz.partial_ratio(needle, haystack))
            else:
                if needle in haystack:
                    score = 100
                else:
                    score = int(SequenceMatcher(None, needle, haystack).ratio() * 100)
            if score >= 55:
                matches.append((score, self._row_to_card(row)))
        matches.sort(key=lambda item: (-item[0], item[1].card_id))
        return matches[:limit]

    def ensure_player(self, player_id: int, username: str) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO Players (player_id, username)
                VALUES (?, ?)
                ON CONFLICT(player_id) DO UPDATE SET username = excluded.username
                """,
                (player_id, username),
            )

    def record_round_win(
        self,
        player_id: int,
        username: str,
        black_card: str,
        white_card: str,
    ) -> None:
        self.ensure_player(player_id, username)
        with self.conn:
            self.conn.execute(
                "UPDATE Players SET wins = wins + 1 WHERE player_id = ?",
                (player_id,),
            )
            self.conn.execute(
                "INSERT INTO WinningCards (player_id, black_card_text, white_card_text) VALUES (?, ?, ?)",
                (player_id, black_card, white_card),
            )

    def record_game_complete(self, participant_ids: list[int], winner_id: int | None) -> None:
        with self.conn:
            for pid in participant_ids:
                self.conn.execute(
                    "UPDATE Players SET games_played = games_played + 1 WHERE player_id = ?",
                    (pid,),
                )
            if winner_id is not None:
                self.conn.execute(
                    "UPDATE Players SET game_wins = game_wins + 1 WHERE player_id = ?",
                    (winner_id,),
                )

    def get_player_stats(
        self,
        player_id: int | None = None,
        username: str | None = None,
    ) -> PlayerStats | None:
        if player_id is not None:
            row = self.conn.execute(
                "SELECT player_id, username, wins, game_wins, games_played FROM Players WHERE player_id = ?",
                (player_id,),
            ).fetchone()
        elif username:
            row = self.conn.execute(
                "SELECT player_id, username, wins, game_wins, games_played FROM Players "
                "WHERE LOWER(username) = LOWER(?)",
                (username.strip(),),
            ).fetchone()
        else:
            return None
        if row is None:
            return None
        return PlayerStats(
            player_id=int(row["player_id"]),
            username=str(row["username"]),
            round_wins=int(row["wins"]),
            game_wins=int(row["game_wins"]),
            games_played=int(row["games_played"]),
        )

    def get_leaderboard(self, limit: int = 10) -> list[PlayerStats]:
        rows = self.conn.execute(
            """
            SELECT player_id, username, wins, game_wins, games_played
            FROM Players
            ORDER BY game_wins DESC, wins DESC, games_played DESC
            LIMIT ?
            """,
            (max(1, min(25, limit)),),
        ).fetchall()
        return [
            PlayerStats(
                player_id=int(r["player_id"]),
                username=str(r["username"]),
                round_wins=int(r["wins"]),
                game_wins=int(r["game_wins"]),
                games_played=int(r["games_played"]),
            )
            for r in rows
        ]

    @staticmethod
    def _row_to_card(row: sqlite3.Row) -> CardRecord:
        return CardRecord(
            card_id=int(row["card_id"]),
            pack_name=str(row["pack_name"]),
            card_type=str(row["card_type"]),
            card_text=str(row["card_text"]),
            enabled=bool(row["enabled"]),
        )
