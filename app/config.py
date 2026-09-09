"""Application settings, read from the environment.

Deliberately plain stdlib -- no pydantic-settings -- to keep the Vercel bundle
small and cold starts fast.

Nothing here has a credential as a default. The previous version of this app
shipped a live Odds API key as a fallback value in two files, which is exactly
why it sat in git for a year.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Load .env into the environment for local development.

    Hand-rolled rather than pulling in python-dotenv: it is a dozen lines and
    keeps the Vercel bundle smaller. Real environment variables always win, so
    this is inert in production where Vercel injects them directly.
    """
    path = BASE_DIR / ".env"
    try:
        raw = path.read_text()
    except OSError:
        return
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("'\"")
        if key and key not in os.environ:
            os.environ[key] = value


def _flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str
    admin_key: str
    cron_secret: str
    season: int
    # 'no_points': a tied game scores zero for everyone (default).
    # 'push': everyone who picked it receives their confidence anyway.
    tie_rule: str
    # Everyone sees everyone's picks. Flip on to hide a player's picks from the
    # others until each game kicks off.
    hide_until_kickoff: bool
    timezone: str
    build_id: str

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")


def _default_database_url() -> str:
    """Local development falls back to a SQLite file alongside the project."""
    return f"sqlite+pysqlite:///{BASE_DIR / 'pool.db'}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    _load_dotenv()
    url = os.environ.get("DATABASE_URL", "").strip() or _default_database_url()
    # Supabase hands out 'postgresql://' URLs; point them at psycopg 3.
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql+psycopg://", 1)

    return Settings(
        database_url=url,
        admin_key=os.environ.get("ADMIN_KEY", "").strip(),
        cron_secret=os.environ.get("CRON_SECRET", "").strip(),
        season=int(os.environ.get("SEASON", "2026")),
        tie_rule=os.environ.get("TIE_RULE", "no_points").strip(),
        hide_until_kickoff=_flag("HIDE_UNTIL_KICKOFF", False),
        timezone=os.environ.get("APP_TIMEZONE", "America/Chicago"),
        build_id=(os.environ.get("VERCEL_GIT_COMMIT_SHA", "") or "dev")[:8],
    )
