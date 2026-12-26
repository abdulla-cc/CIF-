import time

import pytest
from fastapi.testclient import TestClient

from cif.api.main import app
from cif.crawl.crawler import PageVisit
from cif.db import connect
from cif.jobs.queue import Queue
from cif.worker import Settings, work

GOOD = {"url": "https://a.example", "permission_confirmed": True}


@pytest.fixture
def database(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    monkeypatch.setenv("CIF_DATABASE_URL", url)
    return url


@pytest.fixture
def api(database):
    with TestClient(app, base_url="http://localhost") as client:
        yield client


@pytest.fixture
def queue(database):
    engine = connect(database)
    yield Queue(engine)
    engine.dispose()


def test_new_audit_is_queued_and_can_be_followed(api):
    created = api.post("/api/audits", json=GOOD | {"max_pages": 3, "mode": "scan_only"})

    assert created.status_code == 202
    body = created.json()
    assert (body["url"], body["status"], body["pages"]) == ("https://a.example/", "queued", [])
    assert (body["max_pages"], body["mode"]) == (3, "scan_only")
    assert api.get(created.headers["Location"]).json() == body


@pytest.mark.parametrize("change", [
    {"permission_confirmed": False},
    {"permission_confirmed": None},
    {"permission_confirmed": "true"},
    {"url": "file:///C:/Windows/win.ini"},
    {"url": "https://user:secret@a.example/"},
    {"url": "not a url"},
    {"under": "docs/"},
    {"under": "/docs/"},  # the start page is outside it
    {"max_pages": 0},
    {"max_pages": 26},
    {"max_depth": 6},
    {"mode": "magic"},
    {"max_page": 3},  # a misspelt setting is an error, not silently ignored
])
def test_bad_requests_are_refused_and_nothing_is_queued(api, queue, change):
    assert api.post("/api/audits", json=GOOD | change).status_code == 422
    assert queue.claim() is None


def test_permission_must_be_stated(api, queue):
    assert api.post("/api/audits", json={"url": "https://a.example"}).status_code == 422
    assert queue.claim() is None


def test_pages_appear_while_the_audit_runs(api, queue):
    audit_id = api.post("/api/audits", json=GOOD).json()["id"]
    job = queue.claim()
    for n, (status, report) in enumerate([
            ("scanned", {"score": {"value": 83}, "violations_before": 5}),
            ("scanned", {"violations_before": 0}),  # saved before scores existed
            ("timeout", None)]):
        url = f"https://a.example/{n}"
        queue.save_page(job, PageVisit(url, 0, status, requested_url=url), report)

    body = api.get(f"/api/audits/{audit_id}").json()
    assert body["status"] == "running"
    assert [(p["status"], p["score"], p["problems"]) for p in body["pages"]] == [
        ("scanned", 83, 5), ("scanned", None, 0), ("timeout", None, None)]

    queue.fail(job, "it broke", retry=False)
    body = api.get(f"/api/audits/{audit_id}").json()
    assert (body["status"], body["error"]) == ("failed", "it broke")


@pytest.mark.parametrize(("audit_id", "code"), [(999, 404), (0, 422), (2**63, 422), ("x", 422)])
def test_unknown_audit(api, audit_id, code):
    assert api.get(f"/api/audits/{audit_id}").status_code == code


def test_report_waits_until_the_audit_has_ended(api):
    location = api.post("/api/audits", json=GOOD).headers["Location"]

    early = api.get(f"{location}/report")
    assert (early.status_code, early.json()["detail"]) == (409, "audit 1 is queued")
    assert api.get("/api/audits/999/report").status_code == 404


def test_other_websites_cannot_use_the_api(api, queue):
    # A page on another site can send a form or plain text without the browser asking first.
    text = '{"url": "https://a.example", "permission_confirmed": true}'
    sent = api.post("/api/audits", content=text, headers={"Content-Type": "text/plain"})
    assert sent.status_code == 422
    assert api.get("/api/health", headers={"Host": "evil.example"}).status_code == 400
    # JSON needs the browser's permission check, which is refused.
    asked = api.options("/api/audits", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in asked.headers
    assert queue.claim() is None


def test_api_and_worker_together(api, database, site_url):
    audit_id = api.post("/api/audits", json={
        "url": f"{site_url}/index.html", "permission_confirmed": True, "max_pages": 2,
        "mode": "scan_only"}).json()["id"]

    work(Settings(database, allow_private=True, delay=0), once=True)

    body = api.get(f"/api/audits/{audit_id}").json()
    assert (body["status"], body["error"], len(body["pages"])) == ("done", None, 2)
    report = api.get(f"/api/audits/{audit_id}/report").json()
    assert (report["format_version"], report["status"]) == (1, "done")
    assert [p["report"]["score"]["value"] for p in report["pages"]] == [
        p["score"] for p in body["pages"]]
    assert body["pages"][0]["score"] == 83
    assert body["pages"][0]["problems"] > 0
    assert body["created_at"] < body["finished_at"] <= time.time()


def test_local_addresses_are_refused_by_the_worker(api, database, site_url):
    audit_id = api.post("/api/audits", json=GOOD | {"url": site_url, "mode": "scan_only"}).json()["id"]

    work(Settings(database), once=True)

    body = api.get(f"/api/audits/{audit_id}").json()
    assert body["status"] == "failed"
    assert "non-public address" in body["error"]
