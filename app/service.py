"""Application services: assembling week views and writing picks.

All scoring arithmetic lives in app.scoring; this module only loads rows, calls
those pure functions, and enforces the write rules (kickoff locks and the
confidence ladder) that the previous version left to the browser.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import scoring, sync
from app.config import get_settings
from app.models import Game, Pick, Player
from app.scoring import TEAM_ENTRANT, TeamPick


class PickError(Exception):
    """A pick could not be written. The message is shown to the user."""


@dataclass
class PlayerCard:
    player: Player
    picks: dict[str, Pick]
    picked: int
    ranked: int
    points: int = 0

    @property
    def slug(self) -> str:
        return self.player.slug

    @property
    def name(self) -> str:
        return self.player.display_name


@dataclass
class WeekView:
    season: int
    week: int
    games: list[Game]
    scoring_games: list[Game]
    players: list[Player]
    cards: dict[str, PlayerCard]
    team_picks: dict[str, TeamPick]
    totals: dict[str, int]
    winners: dict[str, str | None]
    now: datetime
    dropped_games: list[Game] = field(default_factory=list)

    @property
    def game_count(self) -> int:
        return len(self.scoring_games)

    @property
    def all_complete(self) -> bool:
        return all(c.ranked == self.game_count for c in self.cards.values())

    @property
    def any_locked(self) -> bool:
        return any(g.is_locked(self.now) for g in self.scoring_games)

    def is_locked(self, game: Game) -> bool:
        return game.is_locked(self.now)

    def locked_ids(self) -> set[str]:
        return {g.espn_id for g in self.scoring_games if g.is_locked(self.now)}


def get_players(session: Session) -> list[Player]:
    return list(
        session.scalars(select(Player).order_by(Player.sort_order, Player.id))
    )


def _to_scoring_picks(picks: dict[str, Pick]) -> dict[str, scoring.Pick]:
    return {
        espn_id: scoring.Pick(espn_id, p.pick_abbr, p.confidence)
        for espn_id, p in picks.items()
    }


def build_week_view(
    session: Session,
    season: int,
    week: int,
    force_sync: bool = False,
    sync_first: bool = True,
) -> WeekView:
    """Assemble everything a week's pages need.

    `sync_first=False` reads only what is already stored, for callers that must
    not touch the network.
    """
    settings = get_settings()
    if sync_first:
        games = sync.ensure_week_synced(session, season, week, force=force_sync)
    else:
        games = sync.week_games(session, season, week)
    scoring_games = [g for g in games if g.counts_for_scoring]
    dropped = [g for g in games if not g.counts_for_scoring]

    players = get_players(session)
    rows = session.scalars(
        select(Pick).where(Pick.season == season, Pick.week == week)
    ).all()

    by_player: dict[int, dict[str, Pick]] = {p.id: {} for p in players}
    valid_ids = {g.espn_id for g in games}
    for pick in rows:
        if pick.player_id in by_player and pick.espn_id in valid_ids:
            by_player[pick.player_id][pick.espn_id] = pick

    cards = {
        p.slug: PlayerCard(
            player=p,
            picks=by_player[p.id],
            picked=sum(
                1
                for espn_id, pk in by_player[p.id].items()
                if pk.pick_abbr and espn_id in {g.espn_id for g in scoring_games}
            ),
            ranked=sum(
                1
                for espn_id, pk in by_player[p.id].items()
                if pk.confidence and espn_id in {g.espn_id for g in scoring_games}
            ),
        )
        for p in players
    }

    picks_by_player = {slug: _to_scoring_picks(c.picks) for slug, c in cards.items()}
    team_picks = scoring.team_consensus(scoring_games, picks_by_player)
    winners = {g.espn_id: g.winner for g in scoring_games}
    totals = scoring.score_week(
        scoring_games, picks_by_player, winners, team_picks, settings.tie_rule
    )
    for slug, card in cards.items():
        card.points = totals.get(slug, 0)

    return WeekView(
        season=season,
        week=week,
        games=games,
        scoring_games=scoring_games,
        players=players,
        cards=cards,
        team_picks=team_picks,
        totals=totals,
        winners=winners,
        now=sync.utcnow(),
        dropped_games=dropped,
    )


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


def set_winner(
    session: Session, player: Player, season: int, week: int, espn_id: str, abbr: str
) -> None:
    """Record which team a player thinks wins one game."""
    game = session.get(Game, espn_id)
    if game is None or game.season != season or game.week != week:
        raise PickError("That game is not part of this week.")
    if not game.counts_for_scoring:
        raise PickError("That game is no longer on the schedule.")
    if game.is_locked(sync.utcnow()):
        raise PickError(f"{game.away_abbr} @ {game.home_abbr} has already kicked off.")
    if abbr not in (game.away_abbr, game.home_abbr):
        raise PickError(f"{abbr} is not playing in that game.")

    pick = session.get(Pick, {"player_id": player.id, "espn_id": espn_id})
    if pick is None:
        pick = Pick(
            player_id=player.id,
            espn_id=espn_id,
            season=season,
            week=week,
            pick_abbr=abbr,
            confidence=None,
        )
        session.add(pick)
    else:
        pick.pick_abbr = abbr


def vegas_order(games: list[Game], picks: dict[str, Pick]) -> list[str]:
    """Games ordered weakest-conviction first, by the Vegas odds on the pick.

    Used to seed the ranking so nobody ever faces an unordered list of sixteen
    games, and so a card is never left worth zero because the ladder was never
    filled in.
    """

    def conviction(game: Game) -> float:
        pick = picks.get(game.espn_id)
        if pick is None or not pick.pick_abbr:
            return 0.0
        prob = game.wp_home if pick.pick_abbr == game.home_abbr else game.wp_away
        if prob is None:
            return 0.5  # no odds for this game: park it mid-ladder
        try:
            return float(prob)
        except (TypeError, ValueError):
            return 0.5

    return [g.espn_id for g in sorted(games, key=lambda g: (conviction(g), g.kickoff))]


def save_ranking(
    session: Session,
    player: Player,
    season: int,
    week: int,
    ordered_ids: list[str],
) -> None:
    """Assign the confidence ladder from an ordering, weakest first.

    Games that have kicked off keep the confidence they already had; the
    remaining games permute over the values left. This is why the ladder is not
    required to be a complete 1..N bijection: if Thursday's game locks with no
    pick on it, its value is simply never available, and demanding a complete
    permutation would lock the player out of their own card for the rest of the
    week.
    """
    view_games = [
        g
        for g in sync.week_games(session, season, week)
        if g.counts_for_scoring
    ]
    games_by_id = {g.espn_id: g for g in view_games}
    now = sync.utcnow()

    existing = {
        p.espn_id: p
        for p in session.scalars(
            select(Pick).where(
                Pick.player_id == player.id, Pick.season == season, Pick.week == week
            )
        )
    }

    locked_conf: dict[str, int] = {
        espn_id: pick.confidence
        for espn_id, pick in existing.items()
        if pick.confidence and espn_id in games_by_id and games_by_id[espn_id].is_locked(now)
    }

    submitted = [i for i in ordered_ids if i in games_by_id and i not in locked_conf]
    expected = {
        espn_id
        for espn_id, pick in existing.items()
        if pick.pick_abbr and espn_id in games_by_id and espn_id not in locked_conf
    }
    if set(submitted) != expected:
        raise PickError("That ordering does not match your current picks. Reload and try again.")

    available = sorted(set(range(1, len(view_games) + 1)) - set(locked_conf.values()))
    if len(submitted) > len(available):
        raise PickError("More picks than confidence values available.")

    # Rewrite the whole ladder in one transaction rather than nudging values
    # one at a time. Atomic on both Postgres and SQLite, and it cannot trip the
    # uniqueness constraint halfway through.
    for espn_id in list(existing):
        if espn_id in games_by_id and espn_id not in locked_conf:
            existing[espn_id].confidence = None
    session.flush()

    for position, espn_id in enumerate(submitted):
        existing[espn_id].confidence = available[position]
    session.flush()

    assigned = [
        p.confidence
        for p in existing.values()
        if p.confidence is not None and p.espn_id in games_by_id
    ]
    if len(assigned) != len(set(assigned)):
        raise PickError("Duplicate confidence values; nothing was saved.")


def seed_from_vegas(session: Session, player: Player, season: int, week: int) -> None:
    """Fill the ladder from the betting odds, leaving locked games untouched."""
    games = [g for g in sync.week_games(session, season, week) if g.counts_for_scoring]
    picks = {
        p.espn_id: p
        for p in session.scalars(
            select(Pick).where(
                Pick.player_id == player.id, Pick.season == season, Pick.week == week
            )
        )
    }
    now = sync.utcnow()
    ordered = [
        espn_id
        for espn_id in vegas_order(games, picks)
        if espn_id in picks
        and picks[espn_id].pick_abbr
        and not any(g.espn_id == espn_id and g.is_locked(now) for g in games)
    ]
    save_ranking(session, player, season, week, ordered)


def set_override(
    session: Session, espn_id: str, winner: str | None
) -> Game:
    """Admin: force a winner, or clear back to whatever ESPN reports."""
    game = session.get(Game, espn_id)
    if game is None:
        raise PickError("Unknown game.")
    if winner is None:
        game.winner_override = None
        return game
    if winner not in (game.away_abbr, game.home_abbr, scoring.TIE):
        raise PickError(f"{winner} is not a valid result for that game.")
    game.winner_override = winner
    return game


def clear_week(session: Session, player: Player, season: int, week: int) -> None:
    """Admin: wipe one player's card for a week."""
    session.execute(
        delete(Pick).where(
            Pick.player_id == player.id, Pick.season == season, Pick.week == week
        )
    )


# ---------------------------------------------------------------------------
# Season standings
# ---------------------------------------------------------------------------


@dataclass
class SeasonStandings:
    season: int
    weeks: list[int]
    entrants: list[str]
    per_week: dict[int, dict[str, int]]
    totals: dict[str, int]


def season_standings(session: Session, season: int) -> SeasonStandings:
    """Points per entrant per week, plus season totals.

    Recomputed from picks each time rather than snapshotted. At three players
    and eighteen weeks this is trivial, and a stored total is exactly the thing
    that drifted out of sync in the previous version.
    """
    settings = get_settings()
    players = get_players(session)
    entrants = [p.slug for p in players] + [TEAM_ENTRANT]

    games = list(
        session.scalars(
            select(Game)
            .where(Game.season == season, Game.counts_for_scoring.is_(True))
            .order_by(Game.kickoff_at)
        )
    )
    picks = session.scalars(select(Pick).where(Pick.season == season)).all()

    weeks = sorted({g.week for g in games})
    slug_by_id = {p.id: p.slug for p in players}
    per_week: dict[int, dict[str, int]] = {}
    totals = {name: 0 for name in entrants}

    for week in weeks:
        week_games = [g for g in games if g.week == week]
        ids = {g.espn_id for g in week_games}
        by_player: dict[str, dict[str, scoring.Pick]] = {p.slug: {} for p in players}
        for pick in picks:
            if pick.week == week and pick.espn_id in ids:
                slug = slug_by_id.get(pick.player_id)
                if slug:
                    by_player[slug][pick.espn_id] = scoring.Pick(
                        pick.espn_id, pick.pick_abbr, pick.confidence
                    )
        winners = {g.espn_id: g.winner for g in week_games}
        if not any(winners.values()):
            continue  # nothing graded yet; leave the week out of standings
        scores = scoring.score_week(
            week_games, by_player, winners, None, settings.tie_rule
        )
        per_week[week] = scores
        for name in entrants:
            totals[name] += scores.get(name, 0)

    return SeasonStandings(
        season=season,
        weeks=[w for w in weeks if w in per_week],
        entrants=entrants,
        per_week=per_week,
        totals=totals,
    )


def save_card(
    session: Session,
    player: Player,
    season: int,
    week: int,
    winners: dict[str, str],
    order: list[str],
) -> dict:
    """Apply a whole card in one transaction: winners first, then the ladder.

    The client sends the entire card on a debounce rather than one request per
    tap, so a player reordering their list generates a single write instead of
    the dozens the previous version produced.

    Games that have already kicked off are skipped rather than rejected: a card
    submitted seconds after kickoff should still save everything it legally
    can, and report what it could not.
    """
    games = {
        g.espn_id: g
        for g in sync.week_games(session, season, week)
        if g.counts_for_scoring
    }
    now = sync.utcnow()
    skipped: list[str] = []

    for espn_id, abbr in winners.items():
        game = games.get(espn_id)
        if game is None:
            continue
        if game.is_locked(now):
            skipped.append(f"{game.away_abbr} @ {game.home_abbr}")
            continue
        set_winner(session, player, season, week, espn_id, abbr)
    session.flush()

    if order:
        save_ranking(session, player, season, week, order)

    return {"skipped": skipped}
