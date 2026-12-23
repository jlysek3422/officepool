"""Inputs for the pool optimizer (the Optimal and Inputs tabs).

This is about the *big* pool -- 73 people, paid places plus a weekly prize --
in which Jarrett enters one card. The card is Jarrett's ordinary picks in this
app; everything else about the big pool is separate from the three-person one.

The optimization itself is public/static/optimizer.js and runs in the browser,
which keeps numpy out of the serverless bundle and lets an edited input be
re-solved without a round trip. This module only gathers what it needs:
win probabilities, public picks, standings, and what we already submitted.

Documents in optimizer_state, keyed by season and week:
  market: last pre-kickoff win probability and public picks per game (automatic)
  inputs: per-game overrides, standings and prizes (typed in by us)
"""

from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import kalshi, public_picks, scoring, sync
from app.models import Game, OptimizerState, Pick, Player

logger = logging.getLogger(__name__)

LAST_WEEK = 18
ENTRANT = "jarrett"  # whose picks are the entry in the 73-person pool
PRICE_TTL = timedelta(minutes=5)
MARKET_TTL = timedelta(hours=1)
MARKET_RETRY = timedelta(minutes=10)

DEFAULT_POOL = {
    "pool_size": 73,
    "season_prizes": [300, 200, 100, 50],
    "weekly_prize": 50,
}
# Scores entering week 16 of 2026, from the pool's standings page. Everyone
# below 22nd is unknown and estimated in the browser.
SEED_STANDINGS = {
    (2026, 16): {
        "our_score": 1243,
        "standings": [
            1282, 1272, 1271, 1268, 1266, 1261, 1261, 1260, 1259, 1257, 1255,
            1252, 1252, 1248, 1246, 1243, 1242, 1239, 1235, 1234, 1231,
        ],
    }
}

# How lopsided the public is for a given price, fitted to week 16 of 2026:
# logit(public share) = 3 x logit(win probability). Used only when there is no
# public data (or, inverted, when there are no odds).
PUBLIC_SLOPE = 3.0


class InputError(Exception):
    """Something typed in cannot be used. The message is shown to the user."""


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------

_table_checked: set[str] = set()


def _ensure_table(session: Session) -> None:
    """Create optimizer_state if this database predates it.

    Deploys do not run scripts.init_db, so the table has to arrive with the
    code that needs it. Checked once per process.
    """
    connection = session.connection()
    name = str(connection.engine.url)
    if name not in _table_checked:
        OptimizerState.__table__.create(connection, checkfirst=True)
        _table_checked.add(name)


def _key(kind: str, season: int, week: int) -> str:
    return f"{kind}:{season}:{week}"


def _load(session: Session, kind: str, season: int, week: int) -> dict:
    row = session.get(OptimizerState, _key(kind, season, week))
    return json.loads(row.value) if row else {}


def _store(session: Session, kind: str, season: int, week: int, value: dict) -> None:
    key = _key(kind, season, week)
    row = session.get(OptimizerState, key)
    if row is None:
        row = OptimizerState(key=key)
        session.add(row)
    row.value = json.dumps(value)
    row.updated_at = sync.utcnow()
    session.flush()


# ---------------------------------------------------------------------------
# Market: odds and public picks
# ---------------------------------------------------------------------------


def _eastern():
    """The NFL's calendar. UTC would put every night game on the next day; if
    the timezone data is missing, being a day out is within kalshi.find's
    tolerance."""
    try:
        return ZoneInfo("America/New_York")
    except Exception:
        return timezone.utc


def _logit(p: float) -> float:
    p = min(0.99, max(0.01, p))
    return math.log(p / (1 - p))


def _sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def _estimated_points(p: float, n: int) -> float:
    """Average points the public puts on a team with win probability p."""
    return min(n - 0.2, max(1.2, (0.82 + 0.35 * _logit(p)) * (n + 1) / 2))


def refresh_market(
    session: Session, season: int, week: int, force: bool = False
) -> dict:
    """Update stored win probabilities and public picks for games not started.

    Kalshi's price is the win probability. The sportsbook odds are used only for
    a game Kalshi has never priced; a brief Kalshi outage keeps its last price.
    A started game keeps its pre-kickoff values.
    """
    _ensure_table(session)
    market = _load(session, "market", season, week)
    now = sync.utcnow()
    games = [g for g in sync.week_games(session, season, week) if g.counts_for_scoring]
    upcoming = [g for g in games if not g.is_locked(now)]
    if not upcoming:
        return market

    saved = market.setdefault("games", {})
    before = json.dumps(market, sort_keys=True)
    priced = market.get("priced_at")
    if force or not priced or now - datetime.fromisoformat(priced) > PRICE_TTL:
        prices = kalshi.fetch()
        market["priced_at"] = now.isoformat()
        for game in upcoming:
            day = game.kickoff.astimezone(_eastern()).date()
            price = kalshi.find(prices, day, game.away_abbr, game.home_abbr)
            if price is not None:
                saved.setdefault(game.espn_id, {}).update(p=price, p_source="Kalshi")
    for game in upcoming:
        entry = saved.setdefault(game.espn_id, {})
        if game.wp_away is not None and entry.get("p_source") != "Kalshi":
            entry.update(p=float(game.wp_away), p_source="DraftKings")

    checked = market.get("checked_at")
    wait = MARKET_TTL if market.get("source") else MARKET_RETRY
    if force or not checked or now - datetime.fromisoformat(checked) > wait:
        source, sides = public_picks.fetch(season, week)
        market["checked_at"] = now.isoformat()
        if source:
            market["source"] = source
            market["fetched_at"] = now.isoformat()
        for game in upcoming:
            away, home = sides.get(game.away_abbr), sides.get(game.home_abbr)
            if away and home:
                saved.setdefault(game.espn_id, {}).update(
                    q=away.share, pts_away=away.confidence, pts_home=home.confidence
                )
    if json.dumps(market, sort_keys=True) != before:
        _store(session, "market", season, week, market)
    return market


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def _standings(session: Session, season: int, week: int, own: dict) -> dict:
    """This week's standings, else the most recent ones we have, marked stale."""
    if own.get("standings") is not None:
        return {**own, "as_of": week}
    if (season, week) in SEED_STANDINGS:
        return {**SEED_STANDINGS[(season, week)], "as_of": week}
    for earlier in range(week - 1, 0, -1):
        found = _load(session, "inputs", season, earlier).get("pool") or {}
        if found.get("standings") is None:
            found = SEED_STANDINGS.get((season, earlier)) or {}
        if found:
            return {
                "our_score": found["our_score"],
                "standings": found["standings"],
                "as_of": earlier,
            }
    return {"our_score": 0, "standings": [], "as_of": None}


def _settings(session: Session, season: int, week: int) -> dict:
    """Pool size and prizes carry forward from the last week they were set."""
    for w in range(week, 0, -1):
        pool = _load(session, "inputs", season, w).get("pool")
        if pool:
            return {k: pool[k] for k in DEFAULT_POOL}
    return dict(DEFAULT_POOL)


def _entry(session: Session, season: int, week: int) -> dict[str, Pick]:
    """The entrant's saved picks this week, by game."""
    return {
        p.espn_id: p
        for p in session.scalars(
            select(Pick).join(Player).where(
                Player.slug == ENTRANT, Pick.season == season, Pick.week == week
            )
        )
    }


def build(session: Session, season: int, week: int) -> dict:
    """Everything the two tabs need, as one JSON-ready dict."""
    games: list[Game] = [
        g for g in sync.ensure_week_synced(session, season, week) if g.counts_for_scoring
    ]
    market = refresh_market(session, season, week)
    inputs = _load(session, "inputs", season, week)
    entry = _entry(session, season, week)
    overrides = inputs.get("games") or {}
    pool = _settings(session, season, week)
    standing = _standings(session, season, week, inputs.get("pool") or {})
    now, n = sync.utcnow(), len(games)

    rows = []
    for game in games:
        seen = (market.get("games") or {}).get(game.espn_id) or {}
        p, q = seen.get("p"), seen.get("q")
        if p is None:
            p = _sigmoid(_logit(q) / PUBLIC_SLOPE) if q is not None else 0.5
        auto = {
            "win": p,
            "public": q if q is not None else _sigmoid(PUBLIC_SLOPE * _logit(p)),
            "pts_away": seen.get("pts_away") or _estimated_points(p, n),
            "pts_home": seen.get("pts_home") or _estimated_points(1 - p, n),
        }
        winner = game.winner
        pick = entry.get(game.espn_id)
        rows.append(
            {
                "id": game.espn_id,
                "away": game.away_abbr,
                "home": game.home_abbr,
                "kickoff": game.kickoff.isoformat(),
                "started": game.is_locked(now),
                "result": None if winner is None else
                "tie" if winner == scoring.TIE else
                "away" if winner == game.away_abbr else "home",
                "has_odds": seen.get("p") is not None,
                "has_public": q is not None,
                "auto": auto,
                "override": overrides.get(game.espn_id) or {},
                "win_source": seen.get("p_source"),
                "entered": {
                    "side": "away" if pick.pick_abbr == game.away_abbr else "home",
                    "pts": pick.confidence,
                } if pick and pick.confidence else None,
            }
        )
    return {
        "season": season,
        "week": week,
        "weeks_left": max(0, LAST_WEEK - week),
        "games": rows,
        "source": market.get("source"),
        "fetched_at": market.get("fetched_at"),
        "pool": {**pool, **standing},
    }


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def _number(raw, low: float, high: float, what: str) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise InputError(f"{what} must be a number.") from None
    if not low <= value <= high:  # also rejects NaN
        raise InputError(f"{what} must be between {low:g} and {high:g}.")
    return value


def _week_ids(session: Session, season: int, week: int) -> dict[str, Game]:
    return {
        g.espn_id: g
        for g in session.scalars(
            select(Game).where(Game.season == season, Game.week == week)
        )
        if g.counts_for_scoring
    }


def _check_pick(side, pts, n: int, used: set[int], label: str) -> dict:
    if side not in (None, "", "away", "home"):
        raise InputError(f"{label}: unknown team.")
    value = _number(pts, 1, n, f"{label}: points")
    if value is not None:
        if value != int(value):
            raise InputError(f"{label}: points must be a whole number.")
        if int(value) in used:
            raise InputError(f"{int(value)} points is used on more than one game.")
        used.add(int(value))
    out = {}
    if side:
        out["side"] = side
    if value is not None:
        out["pts"] = int(value)
    return out


def save_inputs(session: Session, season: int, week: int, body: dict) -> None:
    """Validate and store everything on the Inputs tab.

    A blank field means "automatic", so only real overrides are stored.
    """
    if not isinstance(body, dict):
        raise InputError("Nothing to save.")
    games = _week_ids(session, season, week)
    n, used, overrides = len(games), set(), {}
    for espn_id, raw in (body.get("games") or {}).items():
        game = games.get(espn_id)
        if game is None:
            raise InputError("That game is not part of this week. Reload and try again.")
        label = f"{game.away_abbr} @ {game.home_abbr}"
        entry = {
            "win": _number(raw.get("win"), 0.01, 0.99, f"{label}: win %"),
            "public": _number(raw.get("public"), 0, 1, f"{label}: public %"),
            "pts_away": _number(raw.get("pts_away"), 1, n, f"{label}: average points"),
            "pts_home": _number(raw.get("pts_home"), 1, n, f"{label}: average points"),
        }
        entry = {k: v for k, v in entry.items() if v is not None}
        entry.update(_check_pick(raw.get("side"), raw.get("pts"), n, used, label))
        if entry:
            overrides[espn_id] = entry

    raw_pool = body.get("pool") or {}
    size = _number(raw_pool.get("pool_size"), 2, 1000, "Pool size")
    ours = _number(raw_pool.get("our_score"), 0, 5000, "Our score")
    weekly = _number(raw_pool.get("weekly_prize"), 0, 100000, "Weekly prize")
    prizes = [
        _number(x, 0, 100000, "Prize") or 0 for x in raw_pool.get("season_prizes") or []
    ]
    # Null standings: the page was showing an earlier week's and nobody touched
    # them. Storing them here would pass old scores off as this week's.
    raw_standings = raw_pool.get("standings")
    standings = None
    if raw_standings is not None:
        standings = sorted(
            (int(_number(x, 0, 5000, "Standings score") or 0) for x in raw_standings),
            reverse=True,
        )
    if size is None or weekly is None or (standings is not None and ours is None):
        raise InputError("Pool size, our score and weekly prize are required.")
    if len(prizes) > 6 or prizes != sorted(prizes, reverse=True):
        raise InputError("List up to 6 season prizes, largest first.")
    if standings and len(standings) > size - 1:
        raise InputError(
            f"{len(standings)} opponent scores is too many for a pool of {int(size)}."
        )

    _ensure_table(session)
    _store(
        session, "inputs", season, week,
        {
            "games": overrides,
            "pool": {
                "pool_size": int(size),
                "our_score": None if standings is None else int(ours),
                "weekly_prize": weekly,
                "season_prizes": [p for p in prizes if p],
                "standings": standings,
            },
        },
    )


def save_entry(session: Session, season: int, week: int, body: dict) -> None:
    """Write a card into the entrant's own picks for the week.

    Games under way are left exactly as they are: the pool locks each pick at
    kickoff, so rewriting one would record something we did not enter.
    """
    card = body.get("card") if isinstance(body, dict) else None
    if not isinstance(card, dict) or not card:
        raise InputError("Nothing to save.")
    player = session.scalar(select(Player).where(Player.slug == ENTRANT))
    if player is None:
        raise InputError(f"There is no player called {ENTRANT}.")
    games = _week_ids(session, season, week)
    picks = _entry(session, season, week)
    now = sync.utcnow()
    locked = {i for i, g in games.items() if g.is_locked(now)}
    used = {
        p.confidence for i, p in picks.items() if i in locked and p.confidence
    }

    writes = {}
    for espn_id, game in games.items():
        if espn_id in locked:
            continue
        label = f"{game.away_abbr} @ {game.home_abbr}"
        pick = card.get(espn_id) or {}
        entry = _check_pick(pick.get("side"), pick.get("pts"), len(games), used, label)
        if len(entry) != 2:
            raise InputError(f"{label}: needs both a team and points.")
        writes[espn_id] = entry
    if not writes:
        raise InputError("Every game has started, so there is nothing left to change.")

    # Clear the old points first so the reshuffle cannot collide with itself.
    for espn_id in writes:
        if espn_id in picks:
            picks[espn_id].confidence = None
    session.flush()
    for espn_id, entry in writes.items():
        game = games[espn_id]
        pick = picks.get(espn_id)
        if pick is None:
            pick = Pick(player_id=player.id, espn_id=espn_id, season=season, week=week)
            session.add(pick)
        pick.pick_abbr = game.away_abbr if entry["side"] == "away" else game.home_abbr
        pick.confidence = entry["pts"]
    session.flush()
