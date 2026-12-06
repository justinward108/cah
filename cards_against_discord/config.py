"""Settings from environment variables (loaded from .env if present)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    discord_token: str
    db_path: Path
    dev_guild_id: int | None
    default_hand_size: int
    default_timer_seconds: int
    points_to_win: int
    log_level: str


def load_settings(env_path: str | Path | None = None) -> Settings:
    path = Path(env_path or os.environ.get("CAH_ENV", ".env"))
    _load_dotenv(path)

    token = os.environ.get("DISCORD_TOKEN") or os.environ.get("DISCORD_BOT_TOKEN") or ""
    db_path = Path(os.environ.get("DB_PATH", "cah_bot.db"))
    raw_guild = os.environ.get("DEV_GUILD_ID", "").strip()
    dev_guild_id = int(raw_guild) if raw_guild else None

    return Settings(
        discord_token=token.strip(),
        db_path=db_path,
        dev_guild_id=dev_guild_id,
        default_hand_size=max(3, min(15, int(os.environ.get("DEFAULT_HAND_SIZE", "7")))),
        default_timer_seconds=max(5, min(120, int(os.environ.get("DEFAULT_TIMER_SECONDS", "15")))),
        points_to_win=max(1, min(50, int(os.environ.get("POINTS_TO_WIN", "7")))),
        log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    )
