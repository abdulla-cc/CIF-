"""The report format is a promise to the website and to exported files."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from cif.crawl.crawler import PageVisit
from cif.db import connect, migrate
from cif.jobs.queue import Queue
from cif.report import AuditReport, NotFinished, load

SAMPLE = Path(__file__).parent / "data" / "report_v1.json"


@pytest.fixture
def database(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    monkeypatch.setenv("CIF_DATABASE_URL", url)
    engine = connect(url)
    migrate(engine)
    yield engine
    engine.dispose()


def save_sample(engine):
    """Store the sample's pages as the worker would, and fail the audit."""
    sample = json.loads(SAMPLE.read_text(encoding="utf-8"))
    queue = Queue(engine)
    audit_id = queue.add(sample["url"], max_pages=2)
    job = queue.claim()
    for p in sample["pages"]:
        queue.save_page(job, PageVisit(p["url"], p["depth"], p["status"], p["detail"],
                                       requested_url=p["requested_url"]), p["report"])
    return sample, queue, job, audit_id


def test_version_1_files_keep_their_exact_meaning():
    """If this fails, either undo the change to the format or raise format_version. New optional
    fields are fine: add them to the sample."""
    text = SAMPLE.read_text(encoding="utf-8")

    assert AuditReport.model_validate_json(text).model_dump(mode="json") == json.loads(text)


def test_report_is_what_the_worker_saved(database):
    sample, queue, job, audit_id = save_sample(database)
    with pytest.raises(NotFinished):
        load(database, audit_id)

    queue.fail(job, sample["error"], retry=False)
    report = load(database, audit_id)

    assert report.model_dump(mode="json")["pages"] == sample["pages"]
    assert (report.status, report.error) == ("failed", sample["error"])
    assert "not a compliance score" in report.disclaimer
    assert load(database, 999) is None


def test_export_command(database, tmp_path):
    _, queue, job, audit_id = save_sample(database)
    out = tmp_path / "report.json"

    def export(number):
        return subprocess.run([sys.executable, "-m", "cif.report", str(number), "--out", str(out)],
                              capture_output=True, text=True, timeout=60, check=False)

    early = export(audit_id)
    assert early.returncode != 0 and "is running" in early.stderr
    assert "no audit 999" in export(999).stderr
    assert not out.exists()

    queue.finish(job)
    done = export(audit_id)
    assert done.returncode == 0, done.stderr
    saved = AuditReport.model_validate_json(out.read_text(encoding="utf-8"))
    assert saved == load(database, audit_id)
    assert "Café logo" in out.read_text(encoding="utf-8")
