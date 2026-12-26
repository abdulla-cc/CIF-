"""Audits and pages."""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "audits",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("url", sa.String, nullable=False),
        sa.Column("under", sa.String, nullable=False),
        sa.Column("max_pages", sa.Integer, nullable=False),
        sa.Column("max_depth", sa.Integer, nullable=False),
        sa.Column("mode", sa.String, nullable=False),
        sa.Column("created_at", sa.Double, nullable=False),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("worker", sa.String),
        sa.Column("lease_until", sa.Double),
        sa.Column("finished_at", sa.Double),
        sa.Column("error", sa.String),
        sa.CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="audit_status"),
        sa.CheckConstraint("mode IN ('llm', 'baseline', 'scan_only')", name="audit_mode"),
    )
    op.create_index("ix_audits_status_created", "audits", ["status", "created_at"])
    op.create_table(
        "pages",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("audit_id", sa.Integer, sa.ForeignKey("audits.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("requested_url", sa.String, nullable=False),
        sa.Column("url", sa.String, nullable=False),
        sa.Column("depth", sa.Integer, nullable=False),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("detail", sa.String, nullable=False),
        sa.Column("links", sa.JSON, nullable=False),
        sa.Column("report", sa.JSON),
        sa.UniqueConstraint("audit_id", "requested_url", name="uq_page_per_audit"),
        sa.CheckConstraint("status IN ('scanned', 'skipped_robots', 'load_failed', 'timeout')",
                           name="page_status"),
    )


def downgrade() -> None:
    op.drop_table("pages")
    op.drop_table("audits")
