"""The audits table as a job queue.

A worker holds a job through a lease it must keep renewing. If the worker dies the lease runs out
and another worker may claim the job. Every write checks that the lease is still held, so a worker
that was only slow cannot damage a job that has since been given to someone else.
"""

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import Engine, and_, or_, select, update
from sqlalchemy.orm import Session

from cif.crawl.crawler import PageVisit
from cif.db.models import Audit, Page

MAX_ATTEMPTS = 3
LEASE_SECONDS = 60.0


class LostLease(Exception):
    """The job now belongs to another worker, or is finished. Stop working on it."""


@dataclass
class Job:
    audit_id: int
    token: str  # unique per claim, so a worker cannot be confused with its own earlier attempt


@dataclass
class Queue:
    engine: Engine
    lease: float = LEASE_SECONDS
    clock: Callable[[], float] = field(default=time.time)

    def add(self, url: str, **options) -> int:
        with Session(self.engine) as session:
            audit = Audit(url=url, created_at=self.clock(), **options)
            session.add(audit)
            session.commit()
            return audit.id

    def claim(self) -> Job | None:
        """Take the oldest waiting or abandoned job. One UPDATE, so two workers cannot both win."""
        now = self.clock()
        abandoned = and_(Audit.status == "running", Audit.lease_until < now)
        available = or_(Audit.status == "queued", and_(abandoned, Audit.attempts < MAX_ATTEMPTS))
        oldest = (select(Audit.id).where(available).order_by(Audit.created_at, Audit.id).limit(1)
                  .scalar_subquery())
        token = uuid.uuid4().hex
        with self.engine.begin() as connection:
            connection.execute(
                update(Audit).where(abandoned, Audit.attempts >= MAX_ATTEMPTS)
                .values(status="failed", worker=None, lease_until=None, finished_at=now,
                        error=f"stopped unexpectedly {MAX_ATTEMPTS} times"))
            audit_id = connection.scalar(
                update(Audit).where(Audit.id == oldest, available)
                .values(status="running", worker=token, lease_until=now + self.lease,
                        attempts=Audit.attempts + 1)
                .returning(Audit.id))
        return Job(audit_id, token) if audit_id is not None else None

    def renew(self, job: Job) -> None:
        with self.engine.begin() as connection:
            self._update(connection, job, lease_until=self.clock() + self.lease)

    def save_page(self, job: Job, visit: PageVisit, report: dict | None) -> None:
        """Checkpoint: a page is stored and the lease renewed together, or neither happens."""
        with Session(self.engine) as session:
            self._update(session, job, lease_until=self.clock() + self.lease)
            session.add(Page(audit_id=job.audit_id, requested_url=visit.requested_url,
                             url=visit.url, depth=visit.depth, status=visit.status,
                             detail=visit.detail, links=visit.links, report=report))
            session.commit()

    def saved_visits(self, job: Job) -> list[PageVisit]:
        """What earlier attempts already stored, in the form crawl(resume=...) expects."""
        with Session(self.engine) as session:
            return [PageVisit(p.url, p.depth, p.status, p.detail, requested_url=p.requested_url,
                              links=p.links)
                    for p in session.scalars(select(Page).where(Page.audit_id == job.audit_id)
                                             .order_by(Page.id))]

    def finish(self, job: Job) -> None:
        self._end(job, status="done", finished_at=self.clock(), error=None)

    def fail(self, job: Job, error: str, retry: bool = True) -> None:
        """Queue the job again, or give up if retrying cannot help or attempts are used up."""
        with self.engine.connect() as connection:
            attempts = connection.scalar(select(Audit.attempts).where(Audit.id == job.audit_id))
        if retry and attempts is not None and attempts < MAX_ATTEMPTS:
            self._end(job, status="queued", error=error)
        else:
            self._end(job, status="failed", finished_at=self.clock(), error=error)

    def release(self, job: Job) -> None:
        """Give the job back untouched, e.g. when the worker is being shut down."""
        self._end(job, status="queued", attempts=Audit.attempts - 1)

    def _end(self, job: Job, **values) -> None:
        with self.engine.begin() as connection:
            self._update(connection, job, worker=None, lease_until=None, **values)

    @staticmethod
    def _update(connection, job: Job, **values) -> None:
        held = connection.execute(
            update(Audit).where(Audit.id == job.audit_id, Audit.worker == job.token,
                                Audit.status == "running")
            .values(**values).execution_options(synchronize_session=False))
        if held.rowcount != 1:
            raise LostLease(f"audit {job.audit_id}")
