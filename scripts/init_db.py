"""Create the schema and seed the players.

Safe to re-run: tables are created only if missing, and players are matched on
their slug.

    python -m scripts.init_db                     # local SQLite
    DATABASE_URL=postgresql://... python -m scripts.init_db
"""

from __future__ import annotations

import sys

from sqlalchemy import select

from app.config import get_settings
from app.db import create_all, session_scope, wait_for_database
from app.models import Player

DEFAULT_PLAYERS = [
    ("jarrett", "Jarrett"),
    ("connor", "Connor"),
    ("dad", "Dad"),
]


def main() -> int:
    settings = get_settings()
    target = settings.database_url.split("@")[-1] or settings.database_url
    print(f"database: {target}")

    wait_for_database()
    create_all()
    print("schema ready")

    with session_scope() as session:
        for order, (slug, name) in enumerate(DEFAULT_PLAYERS):
            existing = session.scalar(select(Player).where(Player.slug == slug))
            if existing is None:
                session.add(
                    Player(slug=slug, display_name=name, sort_order=order)
                )
                print(f"  + {name}")
            else:
                existing.display_name = name
                existing.sort_order = order
                print(f"  = {name}")

    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
