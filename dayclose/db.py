"""Engine, sessions and the per-day write lock."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from .config import settings


def make_engine(url: str) -> Engine:
    if not url.startswith("sqlite"):
        return create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=20)

    engine = create_engine(url, connect_args={"timeout": 30, "check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _connect(conn, _record):
        conn.isolation_level = None  # SQLAlchemy issues BEGIN itself, below
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")

    @event.listens_for(engine, "begin")
    def _begin(conn):
        # Take the write lock up front so two writers can never interleave.
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


engine = make_engine(settings.database_url)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    with SessionLocal() as db:
        yield db


def lock_day(db: Session, day: date, closing: bool = False) -> None:
    """Serialise writes for one business day until the transaction ends.

    Entries share the journal lock, so different days do not wait for each other.
    Closing a day takes it alone, so no late entry can slip into an earlier day.
    SQLite needs nothing here: every transaction already takes its write lock first.
    """
    if db.get_bind().dialect.name == "postgresql":
        mode = "pg_advisory_xact_lock" if closing else "pg_advisory_xact_lock_shared"
        db.execute(text(f"SELECT {mode}(0)"))  # noqa: S608  fixed names, no input
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": day.toordinal()})


def migrate(target: Engine | None = None) -> None:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    config.attributes["engine"] = target or engine
    command.upgrade(config, "head")
