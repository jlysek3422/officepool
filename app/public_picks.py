"""What the public is picking: pick percentages and average confidence.

The pool never publishes everybody's picks in advance, so the public stands in
for it. Yahoo's pick'em game is the primary source because its
"Confidence Only" distribution reports both numbers the optimizer needs -- the
share of cards on each team and the average confidence points those cards
assigned. ESPN's pick'em game is the fallback and supplies percentages only.

Both are unofficial. Every failure here degrades to "no public data", which the
optimizer replaces with an estimate from the betting odds.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)

YAHOO_URL = "https://football.fantasysports.yahoo.com/pickem/pickdistribution"
ESPN_URL = "https://gambit-api.fantasy.espn.com/apis/v1/challenges/nfl-pickem-{season}"
# ESPN reports each scoring format separately; 1 is plain straight-up picks and
# has by far the most entries. The others include picks against the spread.
ESPN_STRAIGHT_UP = 1

_TIMEOUT = httpx.Timeout(6.0, connect=4.0)
_HEADERS = {"User-Agent": "Mozilla/5.0"}

# Yahoo team slug -> ESPN abbreviation, the pool's team key.
YAHOO_TEAMS = {
    "arizona": "ARI", "atlanta": "ATL", "baltimore": "BAL", "buffalo": "BUF",
    "carolina": "CAR", "chicago": "CHI", "cincinnati": "CIN", "cleveland": "CLE",
    "dallas": "DAL", "denver": "DEN", "detroit": "DET", "green-bay": "GB",
    "houston": "HOU", "indianapolis": "IND", "jacksonville": "JAX",
    "kansas-city": "KC", "la-chargers": "LAC", "la-rams": "LAR",
    "las-vegas": "LV", "miami": "MIA", "minnesota": "MIN", "new-england": "NE",
    "new-orleans": "NO", "ny-giants": "NYG", "ny-jets": "NYJ",
    "philadelphia": "PHI", "pittsburgh": "PIT", "san-francisco": "SF",
    "seattle": "SEA", "tampa-bay": "TB", "tennessee": "TEN", "washington": "WSH",
}


@dataclass(frozen=True)
class PublicSide:
    share: float  # fraction of cards on this team, 0..1
    confidence: float | None  # average points assigned by those cards


def _number(raw: str) -> float | None:
    try:
        return float(raw.strip())
    except ValueError:
        return None


def parse_yahoo(html: str) -> dict[str, PublicSide]:
    """Parse the distribution page into {team abbr: PublicSide}.

    A game that does not parse cleanly is skipped rather than guessed at.
    """
    sides: dict[str, PublicSide] = {}
    for block in html.split('class="ysf-matchup-dist')[1:]:
        teams = re.findall(r"/nfl/teams/([a-z0-9-]+)/", block)[:2]
        shares = re.findall(r'<dd class="percent">\s*(\d+)%', block)[:2]
        average = re.search(
            r"<td>([^<]*)</td>\s*<td[^>]*>Avg\. Confidence</td>\s*<td>([^<]*)</td>", block
        )
        abbrs = [YAHOO_TEAMS.get(t) for t in teams]
        if len(abbrs) != 2 or len(shares) != 2 or None in abbrs:
            logger.warning("unparseable Yahoo matchup: %s", teams)
            continue
        first, second = (int(s) for s in shares)
        if first + second == 0:
            continue  # nobody has picked it yet
        points = [_number(average[1]), _number(average[2])] if average else [None, None]
        for abbr, share, pts in zip(abbrs, (first, second), points):
            sides[abbr] = PublicSide(share / (first + second), pts or None)
    return sides


def parse_espn(payload: dict) -> dict[str, PublicSide]:
    sides: dict[str, PublicSide] = {}
    for proposition in payload.get("propositions") or []:
        counts = {}
        for outcome in proposition.get("possibleOutcomes") or []:
            for counter in outcome.get("choiceCounters") or []:
                if counter.get("scoringFormatId") == ESPN_STRAIGHT_UP:
                    counts[outcome.get("abbrev")] = counter.get("count") or 0
        total = sum(counts.values())
        if len(counts) == 2 and total:
            for abbr, count in counts.items():
                sides[abbr] = PublicSide(count / total, None)
    return sides


def fetch(season: int, week: int) -> tuple[str | None, dict[str, PublicSide]]:
    """Return (source name, sides). (None, {}) if neither source answered."""
    try:
        response = httpx.get(
            YAHOO_URL, params={"gid": "", "week": week, "type": "c"},
            headers=_HEADERS, timeout=_TIMEOUT, follow_redirects=True,
        )
        response.raise_for_status()
        sides = parse_yahoo(response.text)
        if sides:
            return "Yahoo", sides
        logger.warning("Yahoo returned no pick distribution for week %s", week)
    except Exception as exc:
        logger.warning("Yahoo pick distribution failed: %s", exc)

    try:
        response = httpx.get(
            ESPN_URL.format(season=season), params={"scoringPeriodId": week},
            headers=_HEADERS, timeout=_TIMEOUT,
        )
        response.raise_for_status()
        payload = response.json()
        # Without this check a request for another week silently yields this one.
        if payload.get("requestedScoringPeriodId") == week:
            sides = parse_espn(payload)
            if sides:
                return "ESPN", sides
    except Exception as exc:
        logger.warning("ESPN pick distribution failed: %s", exc)
    return None, {}
