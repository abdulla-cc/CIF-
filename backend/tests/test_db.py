import os
import subprocess
import sys
import threading

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from cif.db import connect, migrate
from cif.db.models import Audit, Base, Page


@pytest.fixture
def engine(tmp_path):
    engine = connect(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    migrate(engine)
    yield engine
    engine.dispose()


def new_page(url="https://a.example/", **values):
    return Page(**{"requested_url": url, "url": url, "depth": 0, "status": "scanned"} | values)


def test_migrations_match_the_models_and_can_run_twice(engine):
    migrate(engine)
    with engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []


def test_programs_starting_together_can_all_set_up_a_new_database(tmp_path):
    env = os.environ | {"CIF_DATABASE_URL": f"sqlite:///{(tmp_path / 'new.db').as_posix()}"}
    programs = [subprocess.Popen([sys.executable, "-m", "cif.db"], env=env, text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                for _ in range(3)]
    for program in programs:
        _, error = program.communicate(timeout=60)
        assert program.returncode == 0, error


def test_connection_settings(engine):
    with engine.connect() as connection:
        assert connection.scalar(text("PRAGMA journal_mode")) == "wal"
        assert connection.scalar(text("PRAGMA foreign_keys")) == 1


def test_an_audit_round_trips_with_defaults(engine):
    with Session(engine) as session:
        session.add(Audit(url="https://a.example/", pages=[
            new_page(report={"rules": [1]}, links=["https://a.example/b"]),
            new_page("https://a.example/x", status="load_failed", detail="HTTP 500")]))
        session.commit()
    with Session(engine) as session:
        audit = session.scalars(select(Audit)).one()
        assert (audit.status, audit.attempts, audit.max_pages, audit.worker) == ("queued", 0, 10, None)
        assert audit.pages[0].report == {"rules": [1]}
        assert audit.pages[1].report is None and audit.pages[1].links == []


@pytest.mark.parametrize("bad", [
    lambda: Audit(url="u", status="finished"),
    lambda: Audit(url="u", mode="magic"),
    lambda: Audit(url="u", pages=[new_page(status="clean")]),
    lambda: Audit(url="u", pages=[new_page(), new_page()]),
    lambda: new_page(audit_id=999),
], ids=["audit-status", "mode", "page-status", "same-page-twice", "no-such-audit"])
def test_the_database_itself_rejects_bad_rows(engine, bad):
    with Session(engine) as session, pytest.raises(IntegrityError):
        session.add(bad())
        session.commit()


def test_deleting_an_audit_deletes_its_pages(engine):
    with Session(engine) as session:
        session.add(Audit(url="u", pages=[new_page()]))
        session.commit()
        session.execute(text("DELETE FROM audits"))
        session.commit()
        assert session.scalar(select(func.count()).select_from(Page)) == 0


def test_two_writers_wait_for_each_other_instead_of_failing(engine):
    errors = []

    def write():
        try:
            for _ in range(25):
                with Session(engine) as session:
                    session.add(Audit(url="u"))
                    session.commit()
        except Exception as e:  # noqa: BLE001 - reported by the assertion below
            errors.append(e)

    threads = [threading.Thread(target=write) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with Session(engine) as session:
        assert errors == [] and session.scalar(select(func.count()).select_from(Audit)) == 100
