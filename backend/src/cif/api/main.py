"""The web API: python -m uvicorn cif.api.main:app

It only writes to and reads from the database. The worker (python -m cif.worker) does the audits.
It has no user accounts, so it is for this computer only.
"""

from contextlib import asynccontextmanager
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from cif.crawl.rules import normalise
from cif.db import connect, migrate
from cif.db.models import Audit, Page
from cif.jobs.queue import Queue
from cif.report import AuditReport, NotFinished, load


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.engine = connect()
    migrate(app.state.engine)
    yield
    app.state.engine.dispose()


app = FastAPI(title="CIF", lifespan=lifespan)
# Without this, a website open in the same browser could point its own name at this computer
# (DNS rebinding) and use the API as if it were part of that site.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


class NewAudit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(max_length=2000)
    permission_confirmed: Literal[True] = Field(
        description="I own this website or have permission to audit it.")
    under: str = Field("/", pattern="^/(.*/)?$", max_length=500,
                       description="Stay inside this folder of the site, e.g. /docs/")
    max_pages: int = Field(10, ge=1, le=25)
    max_depth: int = Field(2, ge=0, le=5)
    mode: Literal["llm", "baseline", "scan_only"] = "llm"

    @field_validator("url")
    @classmethod
    def _web_address(cls, value: str) -> str:
        url = normalise(value)
        if url is None:
            raise ValueError("must be a web address starting with http:// or https://")
        return url

    @model_validator(mode="after")
    def _start_inside_folder(self):
        if not urlsplit(self.url).path.startswith(self.under):
            raise ValueError(f"the start page is not under {self.under}")
        return self


class PageStatus(BaseModel):
    url: str
    status: Literal["scanned", "skipped_robots", "load_failed", "timeout"]
    detail: str
    score: int | None  # only scanned pages have one
    problems: int | None


class AuditStatus(BaseModel):
    id: int
    url: str
    under: str
    max_pages: int
    max_depth: int
    mode: Literal["llm", "baseline", "scan_only"]
    status: Literal["queued", "running", "done", "failed"]
    error: str | None  # also set while queued again after a failed attempt
    created_at: float  # Unix seconds
    finished_at: float | None
    pages: list[PageStatus]  # grows while the audit runs


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/audits", status_code=202)
def create_audit(new: NewAudit, request: Request, response: Response) -> AuditStatus:
    """Queue an audit. Whether the address is public and reachable is checked by the worker."""
    engine = request.app.state.engine
    audit_id = Queue(engine).add(**new.model_dump(exclude={"permission_confirmed"}))
    response.headers["Location"] = f"/api/audits/{audit_id}"
    return _status(engine, audit_id)


@app.get("/api/audits/{audit_id}")
def get_audit(audit_id: Annotated[int, Path(ge=1, lt=2**63)], request: Request) -> AuditStatus:
    """Progress of an audit. Ask again every few seconds until it is done or failed."""
    return _status(request.app.state.engine, audit_id)


@app.get("/api/audits/{audit_id}/report")
def get_report(audit_id: Annotated[int, Path(ge=1, lt=2**63)], request: Request) -> AuditReport:
    """The full report, once the audit is done or failed."""
    try:
        report = load(request.app.state.engine, audit_id)
    except NotFinished as e:
        raise HTTPException(409, str(e)) from e
    if report is None:
        raise HTTPException(404, "No such audit")
    return report


def _status(engine, audit_id: int) -> AuditStatus:
    with Session(engine) as session:
        audit = session.get(Audit, audit_id)
        if audit is None:
            raise HTTPException(404, "No such audit")
        # Reports can be large and this is polled, so the database picks out the two numbers.
        pages = session.execute(
            select(Page.url, Page.status, Page.detail,
                   Page.report[("score", "value")].as_integer().label("score"),
                   Page.report["violations_before"].as_integer().label("problems"))
            .where(Page.audit_id == audit_id).order_by(Page.id)).mappings().all()
        fields = AuditStatus.model_fields.keys() - {"pages"}
        return AuditStatus(**{f: getattr(audit, f) for f in fields}, pages=pages)
