"""Tests for the scoring engine.

The centrepiece is `test_matches_original_implementation`, which generates
random pick scenarios and checks the Python port against the ORIGINAL
JavaScript from interface.html, extracted verbatim into
tests/reference/original_team_pick.js and executed with node. That is the real
guarantee that the rewrite preserved the pool's rules.
"""

from __future__ import annotations

import json
import random
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.scoring import (
    TEAM_ENTRANT,
    TIE,
    Pick,
    max_possible,
    missing_confidences,
    score_pick,
    score_week,
    team_consensus,
    validate_ladder,
)

REFERENCE_DIR = Path(__file__).parent / "reference"
BASE = datetime(2026, 9, 10, 0, 20, tzinfo=timezone.utc)
PLAYERS = ["Jarrett", "Connor", "Dad"]


@dataclass(frozen=True)
class G:
    """Minimal GameLike stand-in."""

    espn_id: str
    kickoff_at: datetime
    away_abbr: str
    home_abbr: str


def make_games(n: int) -> list[G]:
    return [
        G(f"g{i}", BASE + timedelta(hours=i * 3), f"A{i}", f"H{i}")
        for i in range(n)
    ]


def ladder(games: list[G], choices: list[str], confidences: list[int]) -> dict[str, Pick]:
    return {
        g.espn_id: Pick(g.espn_id, team, conf)
        for g, team, conf in zip(games, choices, confidences)
    }


# --------------------------------------------------------------------------
# score_pick
# --------------------------------------------------------------------------


def test_correct_pick_scores_its_confidence():
    assert score_pick("SEA", 12, "SEA") == 12


def test_wrong_pick_scores_zero():
    assert score_pick("SEA", 12, "ARI") == 0


def test_ungraded_game_scores_zero():
    assert score_pick("SEA", 12, None) == 0


def test_tie_scores_zero_for_everyone():
    # NFL games can tie; the original implementation had no handling at all.
    assert score_pick("SEA", 16, TIE) == 0
    assert score_pick("ARI", 16, TIE) == 0


# --------------------------------------------------------------------------
# team_consensus
# --------------------------------------------------------------------------


def test_majority_wins_regardless_of_confidence_sum():
    games = make_games(1)
    picks = {
        "Jarrett": {"g0": Pick("g0", "A0", 1)},
        "Connor": {"g0": Pick("g0", "A0", 2)},
        "Dad": {"g0": Pick("g0", "H0", 16)},
    }
    result = team_consensus(games, picks)
    assert result["g0"].pick_abbr == "A0"
    # Majority picked away only weakly -- the margin is legitimately negative.
    assert result["g0"].raw_margin == 3 - 16


def test_split_vote_broken_by_confidence_sum():
    games = make_games(1)
    picks = {
        "Jarrett": {"g0": Pick("g0", "A0", 4)},
        "Connor": {"g0": Pick("g0", "H0", 9)},
    }
    assert team_consensus(games, picks)["g0"].pick_abbr == "H0"


def test_exact_tie_favours_away():
    games = make_games(1)
    picks = {
        "Jarrett": {"g0": Pick("g0", "A0", 7)},
        "Connor": {"g0": Pick("g0", "H0", 7)},
    }
    assert team_consensus(games, picks)["g0"].pick_abbr == "A0"


def test_unpicked_games_are_excluded():
    games = make_games(3)
    picks = {"Jarrett": {"g0": Pick("g0", "A0", 1)}}
    assert set(team_consensus(games, picks)) == {"g0"}


def test_confidence_is_a_dense_ladder_from_one():
    games = make_games(5)
    picks = {
        p: ladder(games, [g.away_abbr for g in games], [1, 2, 3, 4, 5])
        for p in PLAYERS
    }
    confidences = sorted(tp.confidence for tp in team_consensus(games, picks).values())
    assert confidences == [1, 2, 3, 4, 5]


def test_equal_margins_broken_by_later_kickoff():
    # Two games with identical unanimous margins. The original sorted
    # `b.gameTime - a.gameTime`, placing the later kickoff earlier in the
    # ladder, so it receives the LOWER confidence value.
    games = make_games(2)
    picks = {
        p: {
            "g0": Pick("g0", "A0", 5),
            "g1": Pick("g1", "A1", 5),
        }
        for p in PLAYERS
    }
    result = team_consensus(games, picks)
    assert result["g1"].confidence < result["g0"].confidence


def test_unanimous_flag():
    games = make_games(1)
    unanimous = {p: {"g0": Pick("g0", "A0", 1)} for p in PLAYERS}
    assert team_consensus(games, unanimous)["g0"].unanimous is True

    split = dict(unanimous)
    split["Dad"] = {"g0": Pick("g0", "H0", 1)}
    assert team_consensus(games, split)["g0"].unanimous is False


# --------------------------------------------------------------------------
# score_week
# --------------------------------------------------------------------------


def test_score_week_totals_players_and_team():
    games = make_games(3)
    picks = {
        "Jarrett": ladder(games, ["A0", "A1", "A2"], [3, 2, 1]),
        "Connor": ladder(games, ["A0", "H1", "A2"], [1, 3, 2]),
        "Dad": ladder(games, ["A0", "A1", "H2"], [2, 1, 3]),
    }
    winners = {"g0": "A0", "g1": "A1", "g2": "H2"}
    totals = score_week(games, picks, winners)

    assert totals["Jarrett"] == 3 + 2 + 0
    assert totals["Connor"] == 1 + 0 + 0
    assert totals["Dad"] == 2 + 1 + 3
    assert TEAM_ENTRANT in totals


def test_ungraded_games_contribute_nothing():
    games = make_games(2)
    picks = {"Jarrett": ladder(games, ["A0", "A1"], [1, 2])}
    assert score_week(games, picks, {"g0": "A0", "g1": None})["Jarrett"] == 1


# --------------------------------------------------------------------------
# ladder helpers
# --------------------------------------------------------------------------


def test_max_possible_is_triangular():
    assert max_possible(make_games(16)) == 136
    assert max_possible(make_games(13)) == 91


def test_missing_confidences():
    games = make_games(4)
    picks = ladder(games[:2], ["A0", "A1"], [4, 1])
    assert missing_confidences(games, picks) == [2, 3]


def test_validate_ladder_accepts_a_permutation():
    games = make_games(4)
    validate_ladder(games, ladder(games, ["A0", "A1", "A2", "A3"], [3, 1, 4, 2]).values())


def test_validate_ladder_rejects_duplicates():
    games = make_games(3)
    bad = ladder(games, ["A0", "A1", "A2"], [1, 1, 3]).values()
    with pytest.raises(ValueError, match="must be exactly 1..3"):
        validate_ladder(games, bad)


# --------------------------------------------------------------------------
# Differential test against the original JavaScript
# --------------------------------------------------------------------------


def _to_js_scenario(games: list[G], picks: dict[str, dict[str, Pick]]) -> dict:
    """Render a scenario in the shape the original JS expects."""
    return {
        "games": [
            {
                "id": g.espn_id,
                "Away Team": g.away_abbr,
                "Home Team": g.home_abbr,
                "Commence Time": g.kickoff_at.isoformat().replace("+00:00", "Z"),
            }
            for g in games
        ],
        "picks": {
            player: {
                gid: {"team": p.pick_abbr, "confidence": str(p.confidence)}
                for gid, p in player_picks.items()
            }
            for player, player_picks in picks.items()
        },
    }


def _random_scenario(rng: random.Random) -> tuple[list[G], dict[str, dict[str, Pick]]]:
    n = rng.randint(1, 16)
    games = make_games(n)
    picks: dict[str, dict[str, Pick]] = {}
    for player in PLAYERS:
        # Sometimes a player has only partially filled their card.
        filled = rng.randint(0, n)
        chosen = rng.sample(games, filled)
        confidences = rng.sample(range(1, n + 1), filled)
        picks[player] = {
            g.espn_id: Pick(
                g.espn_id, rng.choice([g.away_abbr, g.home_abbr]), c
            )
            for g, c in zip(chosen, confidences)
        }
    return games, picks


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_matches_original_implementation(tmp_path):
    """The Python port must agree with the original JS on every scenario.

    This is the test that actually protects the pool's rules through the
    rewrite: same majority handling, same tiebreaks, same 1..N re-ranking,
    including partially-filled cards.
    """
    rng = random.Random(20260907)
    scenarios = [_random_scenario(rng) for _ in range(300)]

    payload = [_to_js_scenario(games, picks) for games, picks in scenarios]
    scenario_file = tmp_path / "scenarios.json"
    scenario_file.write_text(json.dumps(payload))

    completed = subprocess.run(
        ["node", str(REFERENCE_DIR / "run_original.js"), str(scenario_file)],
        capture_output=True,
        text=True,
        check=True,
    )
    expected = json.loads(completed.stdout)

    for index, ((games, picks), js_result) in enumerate(zip(scenarios, expected)):
        actual = {
            gid: {"pick": tp.pick_abbr, "confidence": tp.confidence}
            for gid, tp in team_consensus(games, picks).items()
        }
        assert actual == js_result, f"divergence in scenario {index}"
