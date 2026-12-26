"""The report of a whole audit, in one versioned format used by the API, the command line and the
public demo site. Export a finished audit: python -m cif.report 3 --out report.json

format_version goes up when a field is removed, renamed or changes meaning. Adding a field with a
default does not change it, so older reports can still be read.
"""

import argparse
from pathlib import Path
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from cif.db import connect, migrate
from cif.db.models import Audit
from cif.pipeline.models import PageReport

DISCLAIMER = ("Automated checks find only some accessibility problems. The score covers automated "
              "checks only and is not a compliance score. A verified fix passes the automated "
              "check; a person should still judge whether it is a good fix.")


class NotFinished(Exception):
    """The audit is still queued or running."""


class ReportPage(BaseModel):
    url: str  # after redirects
    requested_url: str
    depth: int
    status: Literal["scanned", "skipped_robots", "load_failed", "timeout"]
    detail: str = ""
    report: PageReport | None  # None if the page was not scanned, which does not mean it is clean


class AuditReport(BaseModel):
    format_version: Literal[1] = 1
    disclaimer: str = DISCLAIMER
    url: str
    under: str
    max_pages: int
    max_depth: int
    mode: Literal["llm", "baseline", "scan_only"]
    status: Literal["done", "failed"]  # failed: the pages finished before it stopped
    error: str | None = None
    created_at: float  # Unix seconds
    finished_at: float
    pages: list[ReportPage]

    def write(self, path: Path) -> None:
        path.write_text(self.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")


def load(engine: Engine, audit_id: int) -> AuditReport | None:
    """The report of a saved audit, or None if there is no such audit."""
    with Session(engine) as session:
        audit = session.get(Audit, audit_id)
        if audit is None:
            return None
        if audit.status not in ("done", "failed"):
            raise NotFinished(f"audit {audit_id} is {audit.status}")
        pages = [ReportPage.model_validate(page, from_attributes=True) for page in audit.pages]
        fields = AuditReport.model_fields.keys() - {"format_version", "disclaimer", "pages"}
        return AuditReport(**{f: getattr(audit, f) for f in fields}, pages=pages)


def main() -> None:
    parser = argparse.ArgumentParser(description="Export the report of a finished audit as JSON.")
    parser.add_argument("audit_id", type=int)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    engine = connect()
    migrate(engine)
    try:
        report = load(engine, args.audit_id)
    except NotFinished as e:
        raise SystemExit(f"Not exported: {e}.") from None
    finally:
        engine.dispose()
    if report is None:
        raise SystemExit(f"Not exported: there is no audit {args.audit_id}.")
    report.write(args.out)
    print(f"Exported audit {args.audit_id} ({report.status}, {len(report.pages)} pages) "
          f"to {args.out}")


if __name__ == "__main__":
    main()
