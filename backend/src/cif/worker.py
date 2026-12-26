"""Background worker: python -m cif.worker

Takes audits from the queue one at a time. Each runs in its own process, which this one watches:
it renews the lease, and ends an audit that hangs, runs too long or belongs to someone else.
"""

import argparse
import multiprocessing
import os
import signal
import time
from collections.abc import Callable
from dataclasses import dataclass

from playwright.sync_api import sync_playwright
from sqlalchemy.orm import Session

from cif.crawl.rules import Blocked
from cif.db import DATA, connect, migrate
from cif.db.models import Audit
from cif.jobs.queue import Job, LostLease, Queue
from cif.llm.base import Cache, Client, LLMError
from cif.llm.gemini import GeminiProvider
from cif.pipeline.audit import audit_site

DEFAULT_MODEL = "gemini-3.5-flash-lite"
STARTUP = 60.0  # extra seconds for the audit process to start


@dataclass
class Settings:
    database: str | None = None
    page_limit: float = 600.0  # seconds without finishing a page
    audit_limit: float = 3600.0
    allow_private: bool = False  # only for auditing the local test site
    delay: float = 1.0
    model: str = DEFAULT_MODEL
    audit: Callable = audit_site  # replaced in tests


def _client(settings: Settings) -> Client:
    DATA.mkdir(exist_ok=True)
    return Client(GeminiProvider(settings.model), cache=Cache(DATA / "llm_cache.sqlite"))


def run_audit(settings: Settings, job: Job, progress) -> None:
    """Runs in the child process. progress holds the time a page was last finished."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C is the parent's business
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal.SIG_IGN)
    engine = connect(settings.database)
    queue = Queue(engine)
    try:
        with Session(engine) as session:
            audit = session.get_one(Audit, job.audit_id)
            options = {"under": audit.under, "max_pages": audit.max_pages,
                       "max_depth": audit.max_depth}
            url, mode = audit.url, audit.mode
        client = _client(settings) if mode == "llm" else None
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            progress.value = time.time()
            for visit, report in settings.audit(
                    browser, url, client, mode, resume=queue.saved_visits(job),
                    allow_private=settings.allow_private, delay=settings.delay, **options):
                queue.save_page(job, visit, report.model_dump(mode="json") if report else None)
                progress.value = time.time()
            browser.close()
        queue.finish(job)
    except LostLease:
        pass  # someone else has it now
    except (Blocked, ValueError, LLMError) as e:  # the same input would fail the same way again
        queue.fail(job, f"{type(e).__name__}: {e}"[:500], retry=False)
    except Exception as e:  # noqa: BLE001 - recorded on the job, which is retried
        queue.fail(job, f"{type(e).__name__}: {e}"[:500])
    finally:
        engine.dispose()


def supervise(queue: Queue, job: Job, settings: Settings) -> None:
    """Run one audit in a child process and watch it."""
    context = multiprocessing.get_context("spawn")
    started = time.time()
    progress = context.Value("d", 0.0)  # 0 until the child is ready
    child = context.Process(target=run_audit, args=(settings, job, progress), daemon=True)
    child.start()
    try:
        while True:
            child.join(min(queue.lease / 4, settings.page_limit / 4, 5))
            if not child.is_alive():
                if child.exitcode:
                    queue.fail(job, f"the audit process crashed (exit code {child.exitcode})")
                return
            queue.renew(job)
            if time.time() - started > settings.audit_limit:
                _stop(child)
                queue.fail(job, f"stopped after {settings.audit_limit:g} s in total", retry=False)
                return
            if time.time() - (progress.value or started + STARTUP) > settings.page_limit:
                _stop(child)
                queue.fail(job, f"no page finished for {settings.page_limit:g} s")
                return
    except LostLease:
        child.join(10)  # normal when the child has just finished the job and is closing
    except KeyboardInterrupt:
        _stop(child)
        try:
            queue.release(job)
        except LostLease:
            pass
        raise
    finally:
        _stop(child)


def _stop(child) -> None:
    if child.is_alive():
        child.kill()  # Playwright's driver sees the closed pipe and closes the browser
        child.join(10)


def work(settings: Settings, once: bool = False, poll: float = 2.0) -> None:
    engine = connect(settings.database)
    migrate(engine)
    queue = Queue(engine)
    if hasattr(signal, "SIGBREAK"):  # Ctrl+Break on Windows
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    print(f"Worker {os.getpid()} ready. Press Ctrl+C to stop.", flush=True)
    try:
        while True:
            job = queue.claim()
            if job is None:
                if once:
                    return
                time.sleep(poll)
                continue
            print(f"Audit {job.audit_id}: started", flush=True)
            supervise(queue, job, settings)
            with Session(engine) as session:
                audit = session.get_one(Audit, job.audit_id)
                print(f"Audit {job.audit_id}: {audit.status}, {len(audit.pages)} pages saved"
                      + (f" ({audit.error})" if audit.error else ""), flush=True)
    except KeyboardInterrupt:
        print("Stopped. An unfinished audit goes back to the queue.", flush=True)
    finally:
        engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run queued audits.")
    parser.add_argument("--once", action="store_true", help="stop when the queue is empty")
    parser.add_argument("--allow-private", action="store_true",
                        help="allow local addresses, for auditing the test site")
    parser.add_argument("--model", default=os.environ.get("CIF_MODEL", DEFAULT_MODEL))
    args = parser.parse_args()
    work(Settings(allow_private=args.allow_private, model=args.model), once=args.once)


if __name__ == "__main__":
    main()
