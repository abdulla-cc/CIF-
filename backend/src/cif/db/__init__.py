"""Database: connection settings and the migration runner."""

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url

DATA = Path(__file__).resolve().parents[4] / "data"


def connect(url: str | None = None) -> Engine:
    """Engine for url, CIF_DATABASE_URL, or data/cif.db."""
    if url is None:
        url = os.environ.get("CIF_DATABASE_URL")
    if url is None:
        DATA.mkdir(exist_ok=True)
        url = f"sqlite:///{(DATA / 'cif.db').as_posix()}"
    engine = create_engine(url)
    if make_url(url).get_backend_name() == "sqlite":
        @event.listens_for(engine, "connect")
        def _settings(connection, _):
            # The API and the worker both write: WAL lets reads continue meanwhile, and a busy
            # writer waits instead of failing with "database is locked".
            connection.execute("PRAGMA busy_timeout = 10000")
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA foreign_keys = ON")  # SQLite ignores them by default
    return engine


def migrate(engine: Engine) -> None:
    """Create or upgrade the tables."""
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    with engine.begin() as connection:
        if engine.dialect.name == "sqlite":
            # The API and the worker may start together: the second waits here, then finds the
            # tables ready, instead of both trying to create them.
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
