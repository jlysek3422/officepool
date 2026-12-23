"""Database models. SQLAlchemy is the single source of truth for the schema --
there is no parallel .sql file to drift out of sync.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Player(Base):
    __tablename__ = "players"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(32), unique=True)
    display_name: Mapped[str] = mapped_column(String(64))
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0)

    picks: Mapped[list["Pick"]] = relationship(back_populates="player")


class Game(Base):
    __tablename__ = "games"

    espn_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    # Indexed jointly below; a standalone season index would be redundant
    # because Postgres can use the leading column of (season, week).
    season: Mapped[int] = mapped_column(SmallInteger)
    week: Mapped[int] = mapped_column(SmallInteger)
    kickoff_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    away_abbr: Mapped[str] = mapped_column(String(8))
    home_abbr: Mapped[str] = mapped_column(String(8))
    away_name: Mapped[str] = mapped_column(String(64))
    home_name: Mapped[str] = mapped_column(String(64))
    neutral_site: Mapped[bool] = mapped_column(Boolean, default=False)

    status: Mapped[str] = mapped_column(String(16), default="pre")
    away_score: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    home_score: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)

    # What ESPN reported. Never overwritten by an admin.
    espn_winner: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # An admin correction, layered on top. Cleared to fall back to ESPN.
    winner_override: Mapped[str | None] = mapped_column(String(8), nullable=True)

    # Set when a game disappears from ESPN's schedule. Rows are never deleted,
    # because picks hang off them.
    counts_for_scoring: Mapped[bool] = mapped_column(Boolean, default=True)

    ml_away: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ml_home: Mapped[int | None] = mapped_column(Integer, nullable=True)
    wp_away: Mapped[float | None] = mapped_column(Numeric(5, 4), nullable=True)
    wp_home: Mapped[float | None] = mapped_column(Numeric(5, 4), nullable=True)

    synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    picks: Mapped[list["Pick"]] = relationship(back_populates="game")

    __table_args__ = (
        Index("ix_games_season_week", "season", "week"),
        CheckConstraint("away_abbr <> home_abbr", name="ck_games_distinct_teams"),
    )

    @property
    def winner(self) -> str | None:
        """The effective winner: an admin override, else what ESPN reported."""
        return self.winner_override or self.espn_winner

    @property
    def kickoff(self) -> datetime:
        """Kickoff, always timezone-aware.

        Postgres round-trips a timestamptz as aware, but SQLite hands back a
        naive value. Everything stored is UTC, so coerce rather than let the
        two backends disagree.
        """
        value = self.kickoff_at
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)

    def is_locked(self, now: datetime) -> bool:
        return now >= self.kickoff


class Pick(Base):
    __tablename__ = "picks"

    player_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("players.id", ondelete="CASCADE"), primary_key=True
    )
    espn_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("games.espn_id", ondelete="CASCADE"), primary_key=True
    )
    season: Mapped[int] = mapped_column(SmallInteger)
    week: Mapped[int] = mapped_column(SmallInteger)

    pick_abbr: Mapped[str] = mapped_column(String(8))
    # NULL between choosing a winner and assigning the confidence ladder.
    # Both engines treat NULLs as distinct in a unique constraint, so a
    # half-finished card does not collide with itself.
    confidence: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    player: Mapped[Player] = relationship(back_populates="picks")
    game: Mapped[Game] = relationship(back_populates="picks")

    # The uniqueness guarantee -- the thing the old app only ever attempted in
    # the browser -- is added in app.db as dialect-specific DDL: a DEFERRABLE
    # constraint on Postgres, a plain unique index on SQLite. It is not declared
    # here because SQLite rejects the DEFERRABLE clause outright.
    __table_args__ = (
        CheckConstraint(
            "confidence IS NULL OR confidence >= 1",
            name="ck_picks_confidence_positive",
        ),
        Index("ix_picks_week", "season", "week"),
    )


class SyncState(Base):
    """One row per (season, week) recording when ESPN was last polled."""

    __tablename__ = "sync_state"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_success_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    consecutive_errors: Mapped[int] = mapped_column(SmallInteger, default=0)
    detail: Mapped[str | None] = mapped_column(String(512), nullable=True)


class OptimizerState(Base):
    """JSON documents behind the Optimal and Inputs tabs, one per key.

    See app.optimal for the keys. A document store rather than columns because
    the contents are a handful of optional overrides nobody ever queries by.
    """

    __tablename__ = "optimizer_state"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
