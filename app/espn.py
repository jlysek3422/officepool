"""Client for ESPN's public NFL scoreboard API.

This is the single external data source for the pool. One keyless endpoint
supplies the schedule, kickoff times, live status, final scores, and DraftKings
moneylines (from which fair win probabilities are derived).

The endpoint is undocumented and unofficial. Every field access here is
defensive: a missing or renamed field degrades that one attribute rather than
failing the whole sync.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx

logger = logging.getLogger(__name__)

SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
REGULAR_SEASON = 2
TIE = "TIE"

# Response is ~200KB; ESPN is fast but we are on a serverless timeout budget.
_TIMEOUT = httpx.Timeout(10.0, connect=5.0)


@dataclass(frozen=True)
class Game:
    """One NFL game as the pool needs it."""

    espn_id: str
    season: int
    week: int
    kickoff_at: datetime
    away_abbr: str
    home_abbr: str
    away_name: str
    home_name: str
    neutral_site: bool
    status: str  # 'pre' | 'in' | 'post'
    away_score: int | None
    home_score: int | None
    espn_winner: str | None  # team abbr, or TIE; None until final
    ml_away: int | None
    ml_home: int | None
    wp_away: float | None
    wp_home: float | None


@dataclass(frozen=True)
class Week:
    season: int
    season_type: int
    week: int
    games: list[Game]


def american_to_probability(odds: int) -> float:
    """Convert American moneyline odds to implied probability (vig included)."""
    if odds < 0:
        return -odds / (-odds + 100.0)
    return 100.0 / (odds + 100.0)


def fair_probabilities(ml_away: int, ml_home: int) -> tuple[float, float]:
    """De-vig a two-way market into probabilities summing to 1.0.

    Returns (away, home). Divides each side's implied probability by the
    overround, which is the standard multiplicative de-vig.
    """
    away = american_to_probability(ml_away)
    home = american_to_probability(ml_home)
    overround = away + home
    if overround <= 0:
        raise ValueError(f"non-positive overround for {ml_away}/{ml_home}")
    return away / overround, home / overround


def _parse_moneylines(competition: dict) -> tuple[int | None, int | None]:
    """Pull closing moneylines out of the odds block, if present."""
    odds_list = competition.get("odds") or []
    if not odds_list:
        return None, None
    moneyline = odds_list[0].get("moneyline") or {}

    def side(key: str) -> int | None:
        raw = (moneyline.get(key) or {}).get("close", {}).get("odds")
        if raw is None:
            raw = (moneyline.get(key) or {}).get("open", {}).get("odds")
        if raw is None:
            return None
        try:
            return int(str(raw).replace("+", "").strip())
        except ValueError:
            logger.warning("unparseable moneyline %r", raw)
            return None

    return side("away"), side("home")


def _parse_kickoff(raw: str) -> datetime:
    """ESPN returns e.g. '2026-09-10T00:20Z'."""
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(timezone.utc)


def _parse_event(event: dict, season: int, week: int) -> Game | None:
    competitions = event.get("competitions") or []
    if not competitions:
        return None
    comp = competitions[0]

    sides: dict[str, dict] = {}
    for competitor in comp.get("competitors") or []:
        sides[competitor.get("homeAway", "")] = competitor
    if "home" not in sides or "away" not in sides:
        logger.warning("event %s missing a competitor side", event.get("id"))
        return None

    def team_field(side: str, field: str, default: str = "") -> str:
        return (sides[side].get("team") or {}).get(field, default) or default

    def score(side: str) -> int | None:
        raw = sides[side].get("score")
        try:
            return int(raw)
        except (TypeError, ValueError):
            return None

    status_type = (comp.get("status") or {}).get("type") or {}
    state = status_type.get("state", "pre")
    completed = bool(status_type.get("completed"))

    away_abbr = team_field("away", "abbreviation")
    home_abbr = team_field("home", "abbreviation")
    away_score, home_score = score("away"), score("home")

    winner: str | None = None
    if completed and away_score is not None and home_score is not None:
        if away_score > home_score:
            winner = away_abbr
        elif home_score > away_score:
            winner = home_abbr
        else:
            winner = TIE

    ml_away, ml_home = _parse_moneylines(comp)
    wp_away = wp_home = None
    if ml_away is not None and ml_home is not None:
        try:
            wp_away, wp_home = fair_probabilities(ml_away, ml_home)
        except ValueError:
            logger.warning("bad odds pair for event %s", event.get("id"))

    return Game(
        espn_id=str(event["id"]),
        season=season,
        week=week,
        kickoff_at=_parse_kickoff(event["date"]),
        away_abbr=away_abbr,
        home_abbr=home_abbr,
        away_name=team_field("away", "displayName", away_abbr),
        home_name=team_field("home", "displayName", home_abbr),
        neutral_site=bool(comp.get("neutralSite")),
        status=state,
        away_score=away_score,
        home_score=home_score,
        espn_winner=winner,
        ml_away=ml_away,
        ml_home=ml_home,
        wp_away=wp_away,
        wp_home=wp_home,
    )


def fetch_week(season: int | None = None, week: int | None = None) -> Week:
    """Fetch one week of games.

    With no arguments, ESPN returns the *current* week -- this is how the app
    determines what week it is. Never compute the week from a hardcoded season
    start date; that is what broke the previous version of this app.
    """
    params: dict[str, str | int] = {}
    if season is not None and week is not None:
        params = {"dates": season, "seasontype": REGULAR_SEASON, "week": week}

    response = httpx.get(SCOREBOARD_URL, params=params, timeout=_TIMEOUT)
    response.raise_for_status()
    payload = response.json()

    season_block = payload.get("season") or {}
    resolved_season = int(season_block.get("year", season or 0))
    resolved_type = int(season_block.get("type", REGULAR_SEASON))
    resolved_week = int((payload.get("week") or {}).get("number", week or 1))

    games = []
    for event in payload.get("events") or []:
        game = _parse_event(event, resolved_season, resolved_week)
        if game is not None:
            games.append(game)
    games.sort(key=lambda g: (g.kickoff_at, g.espn_id))

    return Week(
        season=resolved_season,
        season_type=resolved_type,
        week=resolved_week,
        games=games,
    )


if __name__ == "__main__":  # pragma: no cover - manual smoke check
    import sys

    args = sys.argv[1:]
    wk = fetch_week(int(args[0]), int(args[1])) if len(args) == 2 else fetch_week()
    print(f"season {wk.season} (type {wk.season_type}) week {wk.week}: {len(wk.games)} games")
    with_odds = 0
    for g in wk.games:
        prob = f"{g.wp_away:.1%}/{g.wp_home:.1%}" if g.wp_away else "--"
        with_odds += g.wp_away is not None
        print(
            f"  {g.kickoff_at:%a %m/%d %H:%MZ}  {g.away_abbr:>3} @ {g.home_abbr:<3}"
            f"  {g.status:<4} {prob:>13}  winner={g.espn_winner or '-'}"
        )
    print(f"moneyline coverage: {with_odds}/{len(wk.games)}")
