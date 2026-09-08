"""Pull a week from ESPN into the database.

    python -m scripts.sync_week          # the current week
    python -m scripts.sync_week 3        # a specific week
"""

from __future__ import annotations

import sys

from app import sync
from app.config import get_settings
from app.db import session_scope


def main() -> int:
    settings = get_settings()
    with session_scope() as session:
        week = int(sys.argv[1]) if len(sys.argv) > 1 else sync.current_week(
            session, settings.season
        )
        result = sync.sync_week(session, settings.season, week)
        print(f"season {settings.season} week {week}: {result}")
        for game in sync.week_games(session, settings.season, week):
            print(
                f"  {game.kickoff_at:%a %m/%d %H:%MZ}  "
                f"{game.away_abbr:>3} @ {game.home_abbr:<3}  {game.status:<4} "
                f"winner={game.winner or '-'}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
