"""Tests for the write path: kickoff locks and the confidence ladder.

These are the rules the previous version only enforced in the browser, so they
are the ones most worth holding down with tests.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app import service  # noqa: E402
from app.models import Base, Game, Pick, Player  # noqa: E402
from app.service import PickError  # noqa: E402

NOW = datetime.now(timezone.utc)


@pytest.fixture()
def session():
    # Importing app.db registers the dialect-specific unique constraint on
    # Pick.__table__, so create_all() brings it along.
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


@pytest.fixture()
def world(session):
    players = [
        Player(slug="jarrett", display_name="Jarrett", sort_order=0),
        Player(slug="connor", display_name="Connor", sort_order=1),
        Player(slug="dad", display_name="Dad", sort_order=2),
    ]
    session.add_all(players)
    for i in range(5):
        session.add(
            Game(
                espn_id=f"g{i}",
                season=2026,
                week=1,
                kickoff_at=NOW + timedelta(hours=i + 1),
                away_abbr=f"A{i}",
                home_abbr=f"H{i}",
                away_name=f"Away {i}",
                home_name=f"Home {i}",
                status="pre",
                wp_away=0.4 + i * 0.05,
                wp_home=0.6 - i * 0.05,
            )
        )
    session.flush()
    return players


def _pick_all(session, player, winner="away"):
    games = session.query(Game).order_by(Game.kickoff_at).all()
    winners = {
        g.espn_id: (g.away_abbr if winner == "away" else g.home_abbr) for g in games
    }
    order = [g.espn_id for g in games]
    return service.save_card(session, player, 2026, 1, winners, order)


def test_full_card_gets_a_clean_ladder(session, world):
    _pick_all(session, world[0])
    values = sorted(
        p.confidence
        for p in session.query(Pick).filter(Pick.player_id == world[0].id)
    )
    assert values == [1, 2, 3, 4, 5]


def test_reorder_reverses_the_ladder(session, world):
    _pick_all(session, world[0])
    games = session.query(Game).order_by(Game.kickoff_at).all()
    service.save_ranking(
        session, world[0], 2026, 1, [g.espn_id for g in reversed(games)]
    )
    by_id = {
        p.espn_id: p.confidence
        for p in session.query(Pick).filter(Pick.player_id == world[0].id)
    }
    assert by_id[games[0].espn_id] == 5
    assert by_id[games[-1].espn_id] == 1


def test_winner_cannot_change_after_kickoff(session, world):
    _pick_all(session, world[0])
    game = session.query(Game).order_by(Game.kickoff_at).first()
    game.kickoff_at = NOW - timedelta(hours=1)
    session.flush()

    with pytest.raises(PickError, match="already kicked off"):
        service.set_winner(session, world[0], 2026, 1, game.espn_id, game.home_abbr)


def test_locked_game_keeps_its_confidence_through_a_reorder(session, world):
    """The rule that makes locking and uniqueness coexist.

    A game that has kicked off keeps its value; the rest permute over what is
    left. The ladder is therefore not required to be a complete 1..N bijection
    at all times -- demanding that would lock a player out of their own card
    the moment a game they had not picked kicked off.
    """
    _pick_all(session, world[0])
    games = session.query(Game).order_by(Game.kickoff_at).all()
    locked, rest = games[0], games[1:]
    frozen = (
        session.query(Pick)
        .filter(Pick.player_id == world[0].id, Pick.espn_id == locked.espn_id)
        .one()
        .confidence
    )
    locked.kickoff_at = NOW - timedelta(hours=1)
    session.flush()

    # Submit an order that tries to move everything, including the locked game.
    service.save_ranking(
        session, world[0], 2026, 1, [g.espn_id for g in reversed(games)]
    )

    picks = {
        p.espn_id: p.confidence
        for p in session.query(Pick).filter(Pick.player_id == world[0].id)
    }
    assert picks[locked.espn_id] == frozen
    assert sorted(picks.values()) == [1, 2, 3, 4, 5]
    assert len(set(picks.values())) == 5


def test_save_card_skips_locked_games_instead_of_failing(session, world):
    _pick_all(session, world[0])
    game = session.query(Game).order_by(Game.kickoff_at).first()
    game.kickoff_at = NOW - timedelta(hours=1)
    session.flush()

    result = service.save_card(
        session, world[0], 2026, 1, {game.espn_id: game.home_abbr}, []
    )
    assert result["skipped"] == [f"{game.away_abbr} @ {game.home_abbr}"]


def test_cannot_pick_a_team_that_is_not_playing(session, world):
    game = session.query(Game).first()
    with pytest.raises(PickError, match="not playing"):
        service.set_winner(session, world[0], 2026, 1, game.espn_id, "ZZZ")


def test_week_view_scores_all_four_entrants(session, world):
    for player in world:
        _pick_all(session, player)
    for game in session.query(Game):
        game.espn_winner = game.away_abbr
        game.status = "post"
    session.flush()

    # sync_first=False keeps the test off the network.
    view = service.build_week_view(session, 2026, 1, sync_first=False)
    assert view.totals["jarrett"] == 15  # 1+2+3+4+5, every pick correct
    assert "TEAM" in view.totals
    assert view.all_complete


def test_seed_from_vegas_orders_by_win_probability(session, world):
    games = session.query(Game).order_by(Game.kickoff_at).all()
    # Pick every home team; wp_home descends across the fixtures.
    service.save_card(
        session,
        world[0],
        2026,
        1,
        {g.espn_id: g.home_abbr for g in games},
        [g.espn_id for g in games],
    )
    service.seed_from_vegas(session, world[0], 2026, 1)
    picks = {
        p.espn_id: p.confidence
        for p in session.query(Pick).filter(Pick.player_id == world[0].id)
    }
    # Highest win probability earns the most points.
    assert picks[games[0].espn_id] == 5
    assert picks[games[-1].espn_id] == 1
