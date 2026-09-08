"""Database engine and session management.

Two deployment shapes are supported:

* **Production**: Supabase Postgres reached through the transaction pooler on
  port 6543. This requires ``NullPool`` (the pooler does the pooling; a second
  pool on top of it exhausts Supabase's connection limit from serverless) and
  ``prepare_threshold=None`` (transaction-mode pooling cannot carry named
  prepared statements between statements, which otherwise surfaces as
  intermittent "prepared statement already exists" errors under concurrency).
* **Local development**: a SQLite file, so the app runs with no services.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import DDL, create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.models import Base, Pick

logger = logging.getLogger(__name__)

_settings = get_settings()

if _settings.is_postgres:
    _engine = create_engine(
        _settings.database_url,
        poolclass=NullPool,
        connect_args={"prepare_threshold": None, "connect_timeout": 10},
        future=True,
    )
else:
    _engine = create_engine(
        _settings.database_url,
        connect_args={"check_same_thread": False},
        future=True,
    )

SessionLocal = sessionmaker(bind=_engine, autoflush=False, expire_on_commit=False)


# No player may use the same confidence value twice in a week.
#
# Postgres gets a DEFERRABLE constraint so a multi-row ladder rewrite can
# collide transiently inside a transaction and still commit. SQLite has no such
# clause, so it gets an ordinary unique index -- which is sufficient because the
# write path clears the whole ladder and reassigns it in one transaction rather
# than nudging values one at a time.
#
# Both engines treat NULLs as distinct, so a half-finished card (winners chosen,
# nothing ranked yet) does not collide with itself.
event.listen(
    Pick.__table__,
    "after_create",
    DDL(
        "ALTER TABLE picks ADD CONSTRAINT uq_picks_confidence "
        "UNIQUE (player_id, season, week, confidence) DEFERRABLE INITIALLY DEFERRED"
    ).execute_if(dialect="postgresql"),
)
event.listen(
    Pick.__table__,
    "after_create",
    DDL(
        "CREATE UNIQUE INDEX uq_picks_confidence "
        "ON picks (player_id, season, week, confidence)"
    ).execute_if(dialect="sqlite"),
)


def get_engine():
    return _engine


def wait_for_database(retries: int = 2) -> None:
    """Open one connection, retrying briefly.

    A Supabase free-tier project suspends after a week of inactivity, and the
    first connection after a wake-up can fail while the instance starts. This
    is deliberately separate from `session_scope`: retrying has to happen
    *before* any work is handed out, never around a caller's transaction.
    """
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            with _engine.connect() as connection:
                connection.exec_driver_sql("SELECT 1")
            return
        except OperationalError as exc:
            last = exc
            if attempt == retries:
                break
            wait = 2**attempt
            logger.warning("database not ready, retrying in %ss: %s", wait, exc)
            time.sleep(wait)
    raise RuntimeError(f"could not reach the database: {last}")


@contextmanager
def session_scope() -> Iterator[Session]:
    """Yield a session, committing on success and rolling back on error.

    Exactly one yield, on every path. A @contextmanager that yields again after
    an exception is thrown into it raises "generator didn't stop after
    throw()", which replaces the real error with a useless one.
    """
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_session() -> Iterator[Session]:
    """FastAPI dependency."""
    with session_scope() as session:
        yield session


def create_all() -> None:
    Base.metadata.create_all(_engine)
