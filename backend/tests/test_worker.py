import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from cif.crawl.crawler import PageVisit
from cif.db import connect, migrate
from cif.db.models import Audit
from cif.jobs.queue import Queue
from cif.llm.base import QuotaExhausted
from cif.worker import Settings, work


# Fake audits run in a child process, so they must be importable top-level functions.
def visit(n):
    url = f"https://a.example/{n}"
    return PageVisit(url, 0, "scanned", requested_url=url)


def crashes_once(browser, url, client, mode, resume, **options):
    done = len(list(resume))
    yield visit(done), None
    if done == 0:
        os._exit(3)


def hangs(browser, url, client, mode, resume, **options):
    if not list(resume):
        yield visit(0), None
    time.sleep(60)


def endless(browser, url, client, mode, resume, **options):
    n = 0
    while True:
        yield visit(n), None
        n += 1
        time.sleep(0.2)


def out_of_quota(browser, url, client, mode, resume, **options):
    yield visit(0), None
    raise QuotaExhausted("daily limit reached")


@pytest.fixture
def database(tmp_path):
    url = f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    engine = connect(url)
    migrate(engine)
    yield url, Queue(engine)
    engine.dispose()


def result(queue):
    with Session(queue.engine) as session:
        audit = session.scalars(select(Audit)).one()
        return audit.status, audit.attempts, len(audit.pages), audit.error


def run(database, audit, **settings):
    url, queue = database
    queue.add("https://a.example/", mode="scan_only")
    work(Settings(database=url, audit=audit, **settings), once=True)
    return result(queue)


def test_crash_is_retried_and_resumes_from_the_saved_page(database):
    assert run(database, crashes_once) == ("done", 2, 2, None)


def test_a_hanging_page_is_stopped_and_finally_given_up(database):
    status, attempts, pages, error = run(database, hangs, page_limit=2)
    assert (status, attempts, pages) == ("failed", 3, 1) and "no page finished" in error


def test_an_endless_audit_is_stopped_but_keeps_its_pages(database):
    status, attempts, pages, error = run(database, endless, audit_limit=4)
    assert (status, attempts) == ("failed", 1) and pages > 1 and "in total" in error


def test_running_out_of_quota_is_reported_not_retried(database):
    status, attempts, pages, error = run(database, out_of_quota)
    assert (status, attempts, pages) == ("failed", 1, 1) and "daily limit" in error


def test_a_real_audit_of_the_test_shop(database, site_url):
    url, queue = database
    queue.add(f"{site_url}/index.html", mode="scan_only", max_pages=3, max_depth=1)
    work(Settings(database=url, allow_private=True, delay=0), once=True)
    with Session(queue.engine) as session:
        shop = session.scalars(select(Audit)).one()
        assert shop.status == "done" and [p.status for p in shop.pages].count("scanned") == 3
        assert shop.pages[0].report["violations_before"] == 4


def test_private_address_fails_at_once(database):
    url, queue = database
    queue.add("http://127.0.0.1/", mode="scan_only")
    work(Settings(database=url), once=True)
    status, attempts, pages, error = result(queue)
    assert (status, attempts, pages) == ("failed", 1, 0) and "Blocked" in error


def test_ctrl_c_puts_the_audit_back(database, tmp_path):
    url, queue = database
    queue.add("https://a.example/", mode="scan_only")
    script = tmp_path / "run.py"
    script.write_text(
        f"import sys; sys.path.insert(0, {str(Path(__file__).parent)!r})\n"
        "from test_worker import endless\nfrom cif.worker import Settings, work\n"
        f"if __name__ == '__main__': work(Settings(database={url!r}, audit=endless))\n",
        encoding="utf-8")
    windows = sys.platform == "win32"
    flags = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if windows else {}
    worker = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True, **flags)
    deadline = time.time() + 30
    while result(queue)[2] < 1 and time.time() < deadline:
        time.sleep(0.2)
    # Windows can only send Ctrl+Break to another process group; run.py treats both alike.
    worker.send_signal(signal.CTRL_BREAK_EVENT if windows else signal.SIGINT)
    output, _ = worker.communicate(timeout=20)
    status, attempts, pages, _ = result(queue)
    assert "goes back to the queue" in output
    assert (status, attempts) == ("queued", 0) and pages >= 1
