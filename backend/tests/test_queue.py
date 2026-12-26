import threading

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from cif.crawl.crawler import PageVisit
from cif.db import connect, migrate
from cif.db.models import Audit, Page
from cif.jobs.queue import LostLease, Queue


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def queue(tmp_path):
    engine = connect(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    migrate(engine)
    yield Queue(engine, lease=60, clock=Clock())
    engine.dispose()


def row(queue, audit_id):
    with Session(queue.engine) as session:
        return session.get_one(Audit, audit_id)


def visit(url="https://a.example/"):
    return PageVisit(url, 0, "scanned", requested_url=url, links=[url + "b"])


def test_oldest_job_first_then_nothing(queue):
    first = queue.add("https://a.example/", max_pages=3)
    queue.clock.now += 1
    second = queue.add("https://b.example/")
    assert [queue.claim().audit_id, queue.claim().audit_id, queue.claim()] == [first, second, None]
    assert (row(queue, first).status, row(queue, first).attempts, row(queue, first).max_pages) == (
        "running", 1, 3)


def test_many_workers_never_get_the_same_job(queue):
    ids = {queue.add(f"https://a.example/{n}") for n in range(40)}
    claimed, errors, start = [], [], threading.Barrier(8)

    def work():
        try:
            start.wait()
            while job := queue.claim():
                claimed.append(job.audit_id)
        except Exception as e:  # noqa: BLE001 - reported by the assertion below
            errors.append(e)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(claimed) == 40 and set(claimed) == ids


def test_a_dead_workers_job_is_handed_over_but_a_live_ones_is_not(queue):
    audit_id = queue.add("https://a.example/")
    old = queue.claim()
    queue.clock.now += 50
    queue.renew(old)
    queue.clock.now += 50  # past the first lease, inside the renewed one
    assert queue.claim() is None
    queue.clock.now += 11
    new = queue.claim()
    assert new.audit_id == audit_id and new.token != old.token


def test_a_worker_that_lost_its_lease_can_change_nothing(queue):
    audit_id = queue.add("https://a.example/")
    old = queue.claim()
    queue.clock.now += 61
    new = queue.claim()
    for action in (lambda: queue.renew(old), lambda: queue.save_page(old, visit(), None),
                   lambda: queue.finish(old), lambda: queue.fail(old, "x")):
        with pytest.raises(LostLease):
            action()
    assert row(queue, audit_id).status == "running" and queue.saved_visits(new) == []
    queue.finish(new)
    with pytest.raises(LostLease):
        queue.renew(new)


def test_saved_pages_survive_a_crash_and_come_back_for_resuming(queue):
    queue.add("https://a.example/")
    job = queue.claim()
    queue.save_page(job, visit(), {"rules": []})
    queue.clock.now += 61
    again = queue.claim()
    assert queue.saved_visits(again) == [visit()]
    with Session(queue.engine) as session:
        assert session.scalars(select(Page)).one().report == {"rules": []}


def test_crashing_every_time_ends_as_failed(queue):
    audit_id = queue.add("https://a.example/")
    for _ in range(3):
        assert queue.claim()
        queue.clock.now += 61
    assert queue.claim() is None
    assert (row(queue, audit_id).status, row(queue, audit_id).error) == (
        "failed", "stopped unexpectedly 3 times")


def test_released_jobs_do_not_use_up_an_attempt(queue):
    audit_id = queue.add("https://a.example/")
    for _ in range(5):
        queue.release(queue.claim())
    assert (row(queue, audit_id).status, row(queue, audit_id).attempts) == ("queued", 0)


def test_errors_are_retried_up_to_three_attempts_unless_pointless(queue):
    audit_id = queue.add("https://a.example/")
    for expected in ("queued", "queued", "failed"):
        queue.fail(queue.claim(), "browser crashed")
        assert row(queue, audit_id).status == expected
    assert row(queue, audit_id).error == "browser crashed"
    hopeless = queue.add("https://b.example/")
    queue.fail(queue.claim(), "address not allowed", retry=False)
    assert row(queue, hopeless).status == "failed"
