"""Keeping the local game table in step with ESPN.

There are no background workers on serverless, so syncing is lazy: a page render
checks whether the week is stale and refreshes it if so. Every write is an
idempotent upsert, so two people loading the page at once is harmless.

A game row is never deleted. Picks hang off it, and a game vanishing from
ESPN's schedule for a week (a postponement) must not take somebody's picks with
it -- that is how the previous version lost data.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import espn
from app.models import Game, SyncState

logger = logging.getLogger(__name__)

CURRENT_WEEK_KEY = "espn:current"
CURRENT_WEEK_TTL = timedelta(hours=6)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    """SQLite hands back naive datetimes; treat them as UTC."""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def ttl_for(games: list[Game], now: datetime | None = None) -> timedelta:
    """How long this week's data stays fresh, based on what the games are doing.

    Polling hard only matters while something is actually happening.
    """
    now = now or utcnow()
    if not games:
        return timedelta(0)  # nothing cached: sync now

    if any(g.status == "in" for g in games):
        return timedelta(seconds=90)

    # A game that started but has not been marked final yet.
    if any(
        g.status != "post" and (_aware(g.kickoff_at) or now) <= now for g in games
    ):
        return timedelta(minutes=3)

    if all(g.status == "post" for g in games):
        return timedelta(hours=6)

    upcoming = [
        _aware(g.kickoff_at) for g in games if (_aware(g.kickoff_at) or now) > now
    ]
    if upcoming:
        until_next = min(upcoming) - now
        if until_next < timedelta(hours=2):
            return timedelta(minutes=10)
        if until_next < timedelta(hours=24):
            return timedelta(hours=2)
    return timedelta(hours=12)


def _state(session: Session, key: str) -> SyncState:
    state = session.get(SyncState, key)
    if state is None:
        state = SyncState(key=key)
        session.add(state)
    return state


def _apply(game: Game, incoming: espn.Game) -> bool:
    """Copy ESPN's view onto a game row. Returns True if anything changed.

    `winner_override` is deliberately untouched: an admin correction has to
    survive every subsequent sync.
    """
    changed = False
    fields = {
        "season": incoming.season,
        "week": incoming.week,
        "kickoff_at": incoming.kickoff_at,
        "away_abbr": incoming.away_abbr,
        "home_abbr": incoming.home_abbr,
        "away_name": incoming.away_name,
        "home_name": incoming.home_name,
        "neutral_site": incoming.neutral_site,
        "status": incoming.status,
        "away_score": incoming.away_score,
        "home_score": incoming.home_score,
        "espn_winner": incoming.espn_winner,
        "ml_away": incoming.ml_away,
        "ml_home": incoming.ml_home,
        "wp_away": incoming.wp_away,
        "wp_home": incoming.wp_home,
    }
    for name, value in fields.items():
        current = getattr(game, name)
        if name in {"wp_away", "wp_home"} and current is not None and value is not None:
            if abs(float(current) - float(value)) < 1e-6:
                continue
        if name == "kickoff_at":
            if _aware(current) == value:
                continue
        if current != value:
            setattr(game, name, value)
            changed = True

    # A game that had vanished and came back becomes scoreable again.
    if not game.counts_for_scoring:
        game.counts_for_scoring = True
        changed = True

    game.synced_at = utcnow()
    return changed


def sync_week(session: Session, season: int, week: int) -> dict:
    """Fetch one week from ESPN and reconcile it into the games table."""
    key = f"espn:{season}:{week}"
    state = _state(session, key)
    state.last_attempt_at = utcnow()

    try:
        fetched = espn.fetch_week(season, week)
    except Exception as exc:  # network, HTTP, or parse failure
        state.status = "error"
        state.consecutive_errors = (state.consecutive_errors or 0) + 1
        state.detail = f"{type(exc).__name__}: {exc}"[:512]
        logger.warning("ESPN sync failed for %s: %s", key, exc)
        return {"ok": False, "error": str(exc)}

    existing = {
        g.espn_id: g
        for g in session.scalars(
            select(Game).where(Game.season == season, Game.week == week)
        )
    }
    seen: set[str] = set()
    inserted = updated = 0

    for incoming in fetched.games:
        seen.add(incoming.espn_id)
        game = existing.get(incoming.espn_id)
        if game is None:
            game = Game(espn_id=incoming.espn_id)
            session.add(game)
            _apply(game, incoming)
            inserted += 1
        elif _apply(game, incoming):
            updated += 1

    # Games that disappeared from ESPN's schedule stop counting but are kept,
    # along with any picks made on them.
    dropped = 0
    for espn_id, game in existing.items():
        if espn_id not in seen and game.counts_for_scoring:
            game.counts_for_scoring = False
            dropped += 1
            logger.warning("game %s no longer in ESPN week %s-%s", espn_id, season, week)

    state.status = "ok"
    state.last_success_at = utcnow()
    state.consecutive_errors = 0
    state.detail = f"{len(fetched.games)} games"
    # Sessions run with autoflush off, so make the new rows visible to any
    # query that follows in this transaction.
    session.flush()
    return {
        "ok": True,
        "games": len(fetched.games),
        "inserted": inserted,
        "updated": updated,
        "dropped": dropped,
    }


def week_games(session: Session, season: int, week: int) -> list[Game]:
    return list(
        session.scalars(
            select(Game)
            .where(Game.season == season, Game.week == week)
            .order_by(Game.kickoff_at, Game.espn_id)
        )
    )


def ensure_week_synced(
    session: Session, season: int, week: int, force: bool = False
) -> list[Game]:
    """Return the week's games, refreshing from ESPN only if they are stale."""
    games = week_games(session, season, week)
    if not force:
        state = session.get(SyncState, f"espn:{season}:{week}")
        last = _aware(state.last_success_at) if state else None
        if games and last and utcnow() - last < ttl_for(games):
            return games
        # Back off on a broken upstream instead of retrying on every pageview.
        if state and state.consecutive_errors:
            attempted = _aware(state.last_attempt_at)
            backoff = timedelta(minutes=min(2**state.consecutive_errors, 60))
            if games and attempted and utcnow() - attempted < backoff:
                return games

    sync_week(session, season, week)
    return week_games(session, season, week)


def current_week(session: Session, season: int) -> int:
    """Ask ESPN what week it is, cached for a few hours.

    Never computed from a hardcoded season start date -- that arithmetic is what
    left the previous version reporting week 105.
    """
    state = session.get(SyncState, CURRENT_WEEK_KEY)
    last = _aware(state.last_success_at) if state else None
    if state and last and utcnow() - last < CURRENT_WEEK_TTL and state.detail:
        try:
            return int(state.detail)
        except ValueError:
            pass

    state = _state(session, CURRENT_WEEK_KEY)
    state.last_attempt_at = utcnow()
    try:
        fetched = espn.fetch_week()
    except Exception as exc:
        logger.warning("could not resolve current week: %s", exc)
        state.status = "error"
        state.consecutive_errors = (state.consecutive_errors or 0) + 1
        if state.detail and state.detail.isdigit():
            return int(state.detail)
        return _fallback_week(session, season)

    state.status = "ok"
    state.last_success_at = utcnow()
    state.consecutive_errors = 0
    state.detail = str(fetched.week)
    return fetched.week


def _fallback_week(session: Session, season: int) -> int:
    """If ESPN is unreachable, infer the week from kickoff times we already have."""
    now = utcnow()
    rows = session.scalars(
        select(Game).where(Game.season == season).order_by(Game.kickoff_at)
    ).all()
    for game in rows:
        if (_aware(game.kickoff_at) or now) + timedelta(days=1) > now:
            return game.week
    return max((g.week for g in rows), default=1)
