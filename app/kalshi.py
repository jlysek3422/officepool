"""Win probabilities from Kalshi's NFL game markets.

Each game has two contracts, one per team, that pay $1 if that team wins, so a
price is a probability. The midpoint of bid and ask is used rather than the last
trade, which can be hours old, and the two teams are averaged against each other.
A tie settles both at $0.50, which moves a price by well under a cent.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime

import httpx

logger = logging.getLogger(__name__)

MARKETS_URL = "https://api.elections.kalshi.com/trade-api/v2/markets"
SERIES = "KXNFLGAME"
_TIMEOUT = httpx.Timeout(6.0, connect=4.0)

# Kalshi team code -> ESPN abbreviation, where they differ.
ALIASES = {"WAS": "WSH", "JAC": "JAX", "LA": "LAR"}

# A wider market than this is not saying anything precise enough to use.
MAX_SPREAD = 0.10
# Tickers keep the originally scheduled date when a game is moved. Division
# rivals meet twice, but never this close together.
MAX_DAYS_MOVED = 4


def _midpoint(market: dict) -> float | None:
    try:
        bid = float(market["yes_bid_dollars"])
        ask = float(market["yes_ask_dollars"])
    except (KeyError, TypeError, ValueError):
        return None
    if not 0 < bid <= ask < 1 or ask - bid > MAX_SPREAD:
        return None
    return (bid + ask) / 2


def parse(markets: list[dict]) -> list[tuple[date, dict[str, float]]]:
    """Return (scheduled date, {team: win probability}) per usable game."""
    events: dict[str, dict[str, float]] = {}
    for market in markets:
        code = str(market.get("ticker", "")).rpartition("-")[2]
        price = _midpoint(market)
        if code and price is not None:
            events.setdefault(str(market.get("event_ticker")), {})[
                ALIASES.get(code, code)
            ] = price

    games = []
    for ticker, prices in events.items():
        found = re.match(rf"{SERIES}-(\d\d[A-Z]{{3}}\d\d)", ticker)
        total = sum(prices.values())
        if not found or len(prices) != 2 or not 0.9 <= total <= 1.1:
            logger.warning("unusable Kalshi event %s: %s", ticker, prices)
            continue
        day = datetime.strptime(found[1].title(), "%y%b%d").date()
        games.append((day, {team: p / total for team, p in prices.items()}))
    return games


def find(
    games: list[tuple[date, dict[str, float]]], day: date, away: str, home: str
) -> float | None:
    """The away team's win probability in the game played on `day`."""
    matches = [
        (abs((when - day).days), prices[away])
        for when, prices in games
        if away in prices and home in prices
    ]
    if not matches:
        return None
    moved, price = min(matches)
    return price if moved <= MAX_DAYS_MOVED else None


def fetch() -> list[tuple[date, dict[str, float]]]:
    """Every open NFL game market. Empty if Kalshi cannot be reached."""
    markets: list[dict] = []
    cursor = ""
    try:
        for _ in range(5):
            response = httpx.get(
                MARKETS_URL,
                params={
                    "series_ticker": SERIES, "status": "open",
                    "limit": 200, "cursor": cursor,
                },
                timeout=_TIMEOUT,
            )
            response.raise_for_status()
            payload = response.json()
            markets += payload.get("markets") or []
            cursor = payload.get("cursor") or ""
            if not cursor:
                break
        return parse(markets)
    except Exception as exc:
        logger.warning("Kalshi prices failed: %s", exc)
        return []
