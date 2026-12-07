"""SQLite persistence for cards, per-server pack filters, player stats, and winning combos."""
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

GLOBAL_GUILD_ID = 0


@dataclass(frozen=True)
class CardRecord:
    card_id: int
    guild_id: int
    pack_name: str
    card_type: str
    card_text: str
    enabled: bool


@dataclass(frozen=True)
class PlayerStats:
    guild_id: int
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

    def _table_columns(self, table_name: str) -> set[str]:
        rows = self.conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        return {str(r["name"]) for r in rows}

    def setup(self) -> None:
        self._migrate_legacy_cards_if_needed()

        with self.conn:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS Cards (
                    card_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL DEFAULT 0,
                    pack_name TEXT NOT NULL,
                    card_type TEXT NOT NULL CHECK (card_type IN ('black', 'white')),
                    card_text TEXT NOT NULL,
                    UNIQUE(guild_id, pack_name, card_type, card_text)
                );

                CREATE INDEX IF NOT EXISTS idx_cards_guild_type
                    ON Cards (guild_id, card_type);

                CREATE TABLE IF NOT EXISTS GuildPackSettings (
                    guild_id INTEGER NOT NULL,
                    pack_name TEXT NOT NULL COLLATE NOCASE,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY (guild_id, pack_name)
                );

                CREATE TABLE IF NOT EXISTS GuildPlayers (
                    guild_id INTEGER NOT NULL,
                    player_id INTEGER NOT NULL,
                    username TEXT NOT NULL,
                    wins INTEGER NOT NULL DEFAULT 0,
                    game_wins INTEGER NOT NULL DEFAULT 0,
                    games_played INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (guild_id, player_id)
                );

                CREATE TABLE IF NOT EXISTS WinningCards (
                    combination_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL DEFAULT 0,
                    player_id INTEGER NOT NULL,
                    black_card_text TEXT NOT NULL,
                    white_card_text TEXT NOT NULL,
                    votes INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                """
            )

        winning_cols = self._table_columns("WinningCards")
        if winning_cols and "guild_id" not in winning_cols:
            with self.conn:
                self.conn.execute(
                    "ALTER TABLE WinningCards ADD COLUMN guild_id INTEGER NOT NULL DEFAULT 0"
                )

        # Ensure built-in starter packs (guild_id = 0) are always seeded.
        count = self.conn.execute(
            "SELECT COUNT(*) FROM Cards WHERE guild_id = ?", (GLOBAL_GUILD_ID,)
        ).fetchone()[0]
        if count == 0:
            self.seed_starter_packs()

    def _migrate_legacy_cards_if_needed(self) -> None:
        cols = self._table_columns("Cards")
        if not cols or "guild_id" in cols:
            return
        # Upgrade pre-isolation Cards table (which lacked guild_id) in place.
        with self.conn:
            self.conn.executescript(
                """
                ALTER TABLE Cards RENAME TO Cards_legacy;
                CREATE TABLE Cards (
                    card_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL DEFAULT 0,
                    pack_name TEXT NOT NULL,
                    card_type TEXT NOT NULL CHECK (card_type IN ('black', 'white')),
                    card_text TEXT NOT NULL,
                    UNIQUE(guild_id, pack_name, card_type, card_text)
                );
                INSERT OR IGNORE INTO Cards (card_id, guild_id, pack_name, card_type, card_text)
                SELECT card_id, 0, pack_name, card_type, card_text FROM Cards_legacy;
                DROP TABLE Cards_legacy;
                """
            )

    def seed_starter_packs(self) -> int:
        inserted = 0
        with self.conn:
            for pack_name, types in STARTER_PACKS.items():
                for card_type in ("black", "white"):
                    for text in types.get(card_type, []):
                        cur = self.conn.execute(
                            "INSERT OR IGNORE INTO Cards (guild_id, pack_name, card_type, card_text) "
                            "VALUES (?, ?, ?, ?)",
                            (GLOBAL_GUILD_ID, pack_name, card_type, text.strip()),
                        )
                        inserted += cur.rowcount
        return inserted

    def add_card(
        self, guild_id: int, pack_name: str, card_type: str, card_text: str
    ) -> CardRecord:
        if guild_id <= 0:
            raise ValueError("Custom cards must belong to a Discord server.")
        ct = card_type.strip().lower()
        if ct not in ("black", "white"):
            raise ValueError("card_type must be 'black' or 'white'")
        pack = pack_name.strip()
        text = card_text.strip()
        if not pack or not text:
            raise ValueError("pack_name and card_text cannot be empty")
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO Cards (guild_id, pack_name, card_type, card_text) VALUES (?, ?, ?, ?)",
                (guild_id, pack, ct, text),
            )
            self.conn.execute(
                "INSERT OR IGNORE INTO GuildPackSettings (guild_id, pack_name, enabled) VALUES (?, ?, 1)",
                (guild_id, pack),
            )
        return CardRecord(
            card_id=int(cur.lastrowid),
            guild_id=guild_id,
            pack_name=pack,
            card_type=ct,
            card_text=text,
            enabled=True,
        )

    def remove_card(self, guild_id: int, card_id: int) -> CardRecord | None:
        if guild_id <= 0:
            return None
        row = self.conn.execute(
            "SELECT card_id, guild_id, pack_name, card_type, card_text "
            "FROM Cards WHERE card_id = ? AND guild_id = ?",
            (card_id, guild_id),
        ).fetchone()
        if row is None:
            return None
        with self.conn:
            self.conn.execute(
                "DELETE FROM Cards WHERE card_id = ? AND guild_id = ?",
                (card_id, guild_id),
            )
        return CardRecord(
            card_id=int(row["card_id"]),
            guild_id=int(row["guild_id"]),
            pack_name=str(row["pack_name"]),
            card_type=str(row["card_type"]),
            card_text=str(row["card_text"]),
            enabled=True,
        )

    def list_packs(self, guild_id: int) -> list[dict[str, object]]:
        rows = self.conn.execute(
            """
            SELECT
                c.pack_name,
                SUM(CASE WHEN c.card_type = 'black' THEN 1 ELSE 0 END) AS black_count,
                SUM(CASE WHEN c.card_type = 'white' THEN 1 ELSE 0 END) AS white_count,
                COUNT(*) AS total_count,
                MIN(COALESCE(gps.enabled, 1)) AS enabled,
                MAX(CASE WHEN c.guild_id = ? THEN 1 ELSE 0 END) AS has_custom
            FROM Cards c
            LEFT JOIN GuildPackSettings gps
                ON gps.guild_id = ? AND LOWER(gps.pack_name) = LOWER(c.pack_name)
            WHERE c.guild_id IN (0, ?)
            GROUP BY LOWER(c.pack_name)
            ORDER BY c.pack_name COLLATE NOCASE
            """,
            (guild_id, guild_id, guild_id),
        ).fetchall()
        return [
            {
                "pack_name": row["pack_name"],
                "black_count": int(row["black_count"]),
                "white_count": int(row["white_count"]),
                "enabled": bool(row["enabled"]),
                "total_count": int(row["total_count"]),
                "has_custom": bool(row["has_custom"]),
            }
            for row in rows
        ]

    def set_pack_enabled(self, guild_id: int, pack_name: str, enabled: bool) -> int:
        flag = 1 if enabled else 0
        target = pack_name.strip()
        if target.lower() == "all":
            rows = self.conn.execute(
                "SELECT DISTINCT pack_name FROM Cards WHERE guild_id IN (0, ?)",
                (guild_id,),
            ).fetchall()
            packs = [str(r["pack_name"]) for r in rows]
        else:
            rows = self.conn.execute(
                "SELECT DISTINCT pack_name FROM Cards "
                "WHERE guild_id IN (0, ?) AND LOWER(pack_name) = LOWER(?)",
                (guild_id, target),
            ).fetchall()
            packs = [str(r["pack_name"]) for r in rows]

        if not packs:
            return 0

        with self.conn:
            for pname in packs:
                self.conn.execute(
                    """
                    INSERT INTO GuildPackSettings (guild_id, pack_name, enabled)
                    VALUES (?, ?, ?)
                    ON CONFLICT(guild_id, pack_name) DO UPDATE SET enabled = excluded.enabled
                    """,
                    (guild_id, pname, flag),
                )
        return len(packs)

    def fetch_cards(
        self,
        guild_id: int,
        card_type: str,
        pack_name: str | None = None,
        enabled_only: bool = True,
    ) -> list[str]:
        query = """
            SELECT c.card_text
            FROM Cards c
            LEFT JOIN GuildPackSettings gps
                ON gps.guild_id = ? AND LOWER(gps.pack_name) = LOWER(c.pack_name)
            WHERE c.guild_id IN (0, ?)
              AND c.card_type = ?
        """
        params: list[object] = [guild_id, guild_id, card_type.lower()]
        if pack_name:
            query += " AND LOWER(c.pack_name) = LOWER(?)"
            params.append(pack_name.strip())
        if enabled_only:
            query += " AND COALESCE(gps.enabled, 1) = 1"
        rows = self.conn.execute(query, params).fetchall()
        return [str(r["card_text"]) for r in rows]

    def list_cards(
        self,
        guild_id: int,
        pack_name: str | None = None,
        card_type: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[CardRecord]:
        query = """
            SELECT
                c.card_id,
                c.guild_id,
                c.pack_name,
                c.card_type,
                c.card_text,
                COALESCE(gps.enabled, 1) AS enabled
            FROM Cards c
            LEFT JOIN GuildPackSettings gps
                ON gps.guild_id = ? AND LOWER(gps.pack_name) = LOWER(c.pack_name)
            WHERE c.guild_id IN (0, ?)
        """
        params: list[object] = [guild_id, guild_id]
        if pack_name:
            query += " AND LOWER(c.pack_name) = LOWER(?)"
            params.append(pack_name.strip())
        if card_type:
            query += " AND c.card_type = ?"
            params.append(card_type.strip().lower())
        query += " ORDER BY c.card_id ASC LIMIT ? OFFSET ?"
        params.extend([max(1, min(100, limit)), max(0, offset)])
        rows = self.conn.execute(query, params).fetchall()
        return [self._row_to_card(r) for r in rows]

    def search_cards(
        self, guild_id: int, search_term: str, limit: int = 20
    ) -> list[tuple[int, CardRecord]]:
        needle = search_term.strip().lower()
        if not needle:
            return []
        rows = self.conn.execute(
            """
            SELECT
                c.card_id,
                c.guild_id,
                c.pack_name,
                c.card_type,
                c.card_text,
                COALESCE(gps.enabled, 1) AS enabled
            FROM Cards c
            LEFT JOIN GuildPackSettings gps
                ON gps.guild_id = ? AND LOWER(gps.pack_name) = LOWER(c.pack_name)
            WHERE c.guild_id IN (0, ?)
            """,
            (guild_id, guild_id),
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

    def ensure_player(self, guild_id: int, player_id: int, username: str) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO GuildPlayers (guild_id, player_id, username)
                VALUES (?, ?, ?)
                ON CONFLICT(guild_id, player_id) DO UPDATE SET username = excluded.username
                """,
                (guild_id, player_id, username),
            )

    def record_round_win(
        self,
        guild_id: int,
        player_id: int,
        username: str,
        black_card: str,
        white_card: str,
    ) -> None:
        self.ensure_player(guild_id, player_id, username)
        with self.conn:
            self.conn.execute(
                "UPDATE GuildPlayers SET wins = wins + 1 WHERE guild_id = ? AND player_id = ?",
                (guild_id, player_id),
            )
            self.conn.execute(
                "INSERT INTO WinningCards (guild_id, player_id, black_card_text, white_card_text) "
                "VALUES (?, ?, ?, ?)",
                (guild_id, player_id, black_card, white_card),
            )

    def record_game_complete(
        self, guild_id: int, participant_ids: list[int], winner_id: int | None
    ) -> None:
        with self.conn:
            for pid in participant_ids:
                self.conn.execute(
                    "UPDATE GuildPlayers SET games_played = games_played + 1 "
                    "WHERE guild_id = ? AND player_id = ?",
                    (guild_id, pid),
                )
            if winner_id is not None:
                self.conn.execute(
                    "UPDATE GuildPlayers SET game_wins = game_wins + 1 "
                    "WHERE guild_id = ? AND player_id = ?",
                    (guild_id, winner_id),
                )

    def get_player_stats(
        self,
        guild_id: int,
        player_id: int | None = None,
        username: str | None = None,
    ) -> PlayerStats | None:
        if player_id is not None:
            row = self.conn.execute(
                "SELECT guild_id, player_id, username, wins, game_wins, games_played "
                "FROM GuildPlayers WHERE guild_id = ? AND player_id = ?",
                (guild_id, player_id),
            ).fetchone()
        elif username:
            row = self.conn.execute(
                "SELECT guild_id, player_id, username, wins, game_wins, games_played "
                "FROM GuildPlayers WHERE guild_id = ? AND LOWER(username) = LOWER(?)",
                (guild_id, username.strip()),
            ).fetchone()
        else:
            return None
        if row is None:
            return None
        return PlayerStats(
            guild_id=int(row["guild_id"]),
            player_id=int(row["player_id"]),
            username=str(row["username"]),
            round_wins=int(row["wins"]),
            game_wins=int(row["game_wins"]),
            games_played=int(row["games_played"]),
        )

    def get_leaderboard(self, guild_id: int, limit: int = 10) -> list[PlayerStats]:
        rows = self.conn.execute(
            """
            SELECT guild_id, player_id, username, wins, game_wins, games_played
            FROM GuildPlayers
            WHERE guild_id = ?
            ORDER BY game_wins DESC, wins DESC, games_played DESC
            LIMIT ?
            """,
            (guild_id, max(1, min(25, limit))),
        ).fetchall()
        return [
            PlayerStats(
                guild_id=int(r["guild_id"]),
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
            guild_id=int(row["guild_id"]),
            pack_name=str(row["pack_name"]),
            card_type=str(row["card_type"]),
            card_text=str(row["card_text"]),
            enabled=bool(row["enabled"]),
        )
