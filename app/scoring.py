"""Pure scoring logic for the confidence pool. No database, no I/O.

Rules, preserved from the original implementation (interface.html:1307-1390):

* Each player picks a winner for all N games of a week and assigns each game a
  unique confidence value from 1..N. A correct pick scores its confidence; a
  wrong pick scores zero.
* A synthetic fourth entrant, TEAM, is derived from the three players by
  consensus and is scored the same way.

The one rule added here: NFL games can end in a tie, which the original code
never handled. A tie scores zero for everyone.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Mapping, Protocol, Sequence

TIE = "TIE"
TEAM_ENTRANT = "TEAM"


class GameLike(Protocol):
    """Structural type shared by espn.Game and the ORM model."""

    espn_id: str
    kickoff_at: datetime
    away_abbr: str
    home_abbr: str


@dataclass(frozen=True)
class Pick:
    espn_id: str
    pick_abbr: str
    confidence: int | None


@dataclass(frozen=True)
class TeamPick:
    """The consensus pick for one game."""

    espn_id: str
    pick_abbr: str
    confidence: int | None
    raw_margin: int
    votes_for: int
    votes_against: int
    unanimous: bool


def _epoch(value: datetime) -> float:
    """Seconds since the epoch, tolerating a naive datetime.

    Stored kickoffs are UTC, but SQLite returns them naive while Postgres
    returns them aware. Normalising here keeps the ordering identical on both.
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def score_pick(
    pick_abbr: str | None,
    confidence: int | None,
    winner: str | None,
    tie_rule: str = "no_points",
) -> int:
    """Points earned by a single pick.

    An unfinished game, an unranked pick, or a wrong pick scores zero. A tie is
    governed by `tie_rule`: 'no_points' (nobody scores, the default) or 'push'
    (everyone who picked the game receives their confidence, as a sportsbook
    would refund a tied moneyline).
    """
    if not pick_abbr or not confidence or not winner:
        return 0
    if winner == TIE:
        return int(confidence) if tie_rule == "push" else 0
    return int(confidence) if pick_abbr == winner else 0


def _consensus_for_game(
    game: GameLike, picks_by_player: Mapping[str, Mapping[str, Pick]]
) -> tuple[str, int, int, int] | None:
    """Resolve one game's consensus.

    Returns (pick_abbr, raw_margin, votes_for, votes_against), or None when
    nobody has picked this game yet.

    Majority of votes wins. On an equal split the higher sum of confidence wins,
    with the away team taking an exact tie. The raw margin is the winning side's
    confidence sum minus the losing side's, which can legitimately be negative
    when a majority picks a side only weakly.
    """
    away_confidences: list[int] = []
    home_confidences: list[int] = []

    for player_picks in picks_by_player.values():
        pick = player_picks.get(game.espn_id)
        if pick is None or not pick.pick_abbr or not pick.confidence:
            continue
        if pick.pick_abbr == game.away_abbr:
            away_confidences.append(int(pick.confidence))
        elif pick.pick_abbr == game.home_abbr:
            home_confidences.append(int(pick.confidence))

    if not away_confidences and not home_confidences:
        return None

    away_sum, home_sum = sum(away_confidences), sum(home_confidences)
    away_votes, home_votes = len(away_confidences), len(home_confidences)

    if away_votes > home_votes or (away_votes == home_votes and away_sum >= home_sum):
        return game.away_abbr, away_sum - home_sum, away_votes, home_votes
    return game.home_abbr, home_sum - away_sum, home_votes, away_votes


def team_consensus(
    games: Sequence[GameLike], picks_by_player: Mapping[str, Mapping[str, Pick]]
) -> dict[str, TeamPick]:
    """Derive the TEAM entrant's picks and confidence ladder.

    Games are ranked by how strongly the group agreed, weakest first, and then
    assigned confidence 1..N by position. Equal margins are broken by kickoff
    time, with the later kickoff placed *earlier* in the ladder and therefore
    receiving the lower confidence value. That is what the original
    implementation did (it sorted `b.gameTime - a.gameTime`), and the
    differential test in tests/test_scoring.py holds the rewrite to it.
    """
    resolved = []
    for game in games:
        outcome = _consensus_for_game(game, picks_by_player)
        if outcome is None:
            continue
        pick_abbr, raw_margin, votes_for, votes_against = outcome
        resolved.append((game, pick_abbr, raw_margin, votes_for, votes_against))

    resolved.sort(key=lambda row: (row[2], -_epoch(row[0].kickoff_at)))

    return {
        game.espn_id: TeamPick(
            espn_id=game.espn_id,
            pick_abbr=pick_abbr,
            confidence=index + 1,
            raw_margin=raw_margin,
            votes_for=votes_for,
            votes_against=votes_against,
            unanimous=votes_against == 0 and votes_for > 1,
        )
        for index, (game, pick_abbr, raw_margin, votes_for, votes_against) in enumerate(resolved)
    }


def score_week(
    games: Sequence[GameLike],
    picks_by_player: Mapping[str, Mapping[str, Pick]],
    winners: Mapping[str, str | None],
    team_picks: Mapping[str, TeamPick] | None = None,
    tie_rule: str = "no_points",
) -> dict[str, int]:
    """Total points for every entrant this week, including TEAM.

    `winners` maps espn_id to the effective winner (override or ESPN result),
    TIE, or None for a game that has not finished.
    """
    if team_picks is None:
        team_picks = team_consensus(games, picks_by_player)

    totals: dict[str, int] = {name: 0 for name in picks_by_player}
    totals[TEAM_ENTRANT] = 0

    for game in games:
        winner = winners.get(game.espn_id)
        if not winner:
            continue
        for name, player_picks in picks_by_player.items():
            pick = player_picks.get(game.espn_id)
            if pick is not None:
                totals[name] += score_pick(
                    pick.pick_abbr, pick.confidence, winner, tie_rule
                )
        team_pick = team_picks.get(game.espn_id)
        if team_pick is not None:
            totals[TEAM_ENTRANT] += score_pick(
                team_pick.pick_abbr, team_pick.confidence, winner, tie_rule
            )

    return totals


def max_possible(games: Sequence[GameLike]) -> int:
    """Highest score attainable in a week of N games: 1 + 2 + ... + N."""
    n = len(games)
    return n * (n + 1) // 2


def missing_confidences(
    games: Sequence[GameLike], picks: Mapping[str, Pick]
) -> list[int]:
    """Confidence values from 1..N that a player has not yet assigned."""
    used = {int(p.confidence) for p in picks.values() if p.confidence}
    return [value for value in range(1, len(games) + 1) if value not in used]


def validate_ladder(games: Sequence[GameLike], picks: Iterable[Pick]) -> None:
    """Raise ValueError unless the picks form an exact 1..N permutation.

    This is the server-side guarantee the original app only ever attempted in
    the browser.
    """
    confidences = sorted(int(p.confidence) for p in picks)
    expected = list(range(1, len(games) + 1))
    if confidences != expected:
        raise ValueError(
            f"confidence ladder must be exactly 1..{len(games)}, got {confidences}"
        )
