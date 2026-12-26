"""Two tables: audits (each row is also its background job) and the pages of each audit.

Findings, fixes and explanations stay inside the page's report as JSON, in the PageReport shape:
they are always read together, so separate tables would only add joins.
Times are Unix seconds, which compare the same way in SQLite and Postgres.
"""

import time
from typing import Any

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Audit(Base):
    __tablename__ = "audits"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="audit_status"),
        CheckConstraint("mode IN ('llm', 'baseline', 'scan_only')", name="audit_mode"),
        Index("ix_audits_status_created", "status", "created_at"),  # "oldest waiting job"
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str]
    under: Mapped[str] = mapped_column(default="/")
    max_pages: Mapped[int] = mapped_column(default=10)
    max_depth: Mapped[int] = mapped_column(default=2)
    mode: Mapped[str] = mapped_column(default="llm")
    created_at: Mapped[float] = mapped_column(default=time.time)

    status: Mapped[str] = mapped_column(default="queued")
    attempts: Mapped[int] = mapped_column(default=0)
    worker: Mapped[str | None]  # who holds the lease
    lease_until: Mapped[float | None]  # past this, the worker is presumed dead
    finished_at: Mapped[float | None]
    error: Mapped[str | None]

    pages: Mapped[list["Page"]] = relationship(
        order_by="Page.id", cascade="all, delete-orphan", passive_deletes=True)


class Page(Base):
    __tablename__ = "pages"
    __table_args__ = (
        # A resumed audit can never store the same page twice.
        UniqueConstraint("audit_id", "requested_url", name="uq_page_per_audit"),
        CheckConstraint("status IN ('scanned', 'skipped_robots', 'load_failed', 'timeout')",
                        name="page_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    audit_id: Mapped[int] = mapped_column(ForeignKey("audits.id", ondelete="CASCADE"))
    requested_url: Mapped[str]
    url: Mapped[str]  # after redirects
    depth: Mapped[int]
    status: Mapped[str]
    detail: Mapped[str] = mapped_column(default="")
    links: Mapped[list[str]] = mapped_column(JSON, default=list)  # lets a resumed crawl continue
    report: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
