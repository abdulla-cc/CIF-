import threading
import time
from collections import Counter
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import pairwise

import pytest

from cif.crawl import crawler
from cif.crawl.crawler import crawl
from cif.crawl.rules import Blocked, check_address
from cif.pipeline.audit import audit_site


def page(*links, body=""):
    anchors = "".join(f'<a href="{link}">to {link}</a> ' for link in links)
    return (f'<!doctype html><html lang="en"><head><title>t</title></head>'
            f"<body><main><h1>t</h1>{anchors}{body}</main></body></html>")


@contextmanager
def fake_site(pages):
    """pages: path -> html, or (status, headers, body). Records (path, time, user agent)."""
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append((self.path, time.monotonic(), self.headers.get("User-Agent", "")))
            entry = pages.get(self.path, (404, {}, ""))
            if callable(entry):
                entry = entry()
            status, headers, body = entry if isinstance(entry, tuple) else (200, {}, entry)
            self.send_response(status)
            for name, value in ({"Content-Type": "text/html"} | headers).items():
                self.send_header(name, value)
            self.end_headers()
            try:
                self.wfile.write(body.encode())
            except OSError:
                pass  # the browser gave up waiting

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", hits
    finally:
        server.shutdown()
        server.server_close()


def run(browser, url, tmp_path, **options):
    options = {"delay": 0, "allow_private": True} | options
    return [(v.url.removeprefix(url), v.status) for v in crawl(browser, url, tmp_path, **options)]


def test_breadth_first_with_depth_limit_loops_and_external_links(browser, tmp_path):
    with fake_site({
        "/": page("/a", "/b", "/", "/a#top", "https://example.com/", "mailto:x@y.z", "/f.pdf"),
        "/a": page("/a1", "/"), "/b": page("/a"), "/a1": page("/deep"), "/deep": page(),
    }) as (url, hits):
        assert run(browser, url, tmp_path) == [(p, "scanned") for p in ("/", "/a", "/b", "/a1")]
    counts = Counter(path for path, *_ in hits if path != "/favicon.ico")
    assert counts == {"/robots.txt": 1, "/": 1, "/a": 1, "/b": 1, "/a1": 1}
    assert all("CIF-Auditor" in agent for *_, agent in hits)


def test_can_stay_inside_one_folder(browser, tmp_path):
    with fake_site({"/docs/": page("/docs/a", "/blog", "/docs/out"), "/docs/a": page(), "/blog": page(),
                    "/docs/out": (302, {"Location": "/blog"}, "")}) as (url, _):
        visits = list(crawl(browser, url + "/docs/", tmp_path, delay=0, allow_private=True, under="/docs/"))
        assert [(v.url.removeprefix(url), v.status) for v in visits] == [
            ("/docs/", "scanned"), ("/docs/a", "scanned"), ("/docs/out", "load_failed")]
        with pytest.raises(ValueError, match="not under"):
            next(crawl(browser, url + "/", tmp_path, allow_private=True, under="/docs/"))


def test_resume_continues_without_revisiting(browser, tmp_path):
    pages = {"/": page("/a", "/b"), "/a": page("/a1"), "/b": page(), "/a1": page()}
    with fake_site(pages) as (url, hits):
        options = {"delay": 0, "allow_private": True, "max_pages": 4}
        first = []
        for visit in crawl(browser, url, tmp_path, **options):
            first.append(visit)
            if len(first) == 2:
                break  # the worker dies here
        hits.clear()
        rest = list(crawl(browser, url, tmp_path, resume=first, **options))
    assert [v.url.removeprefix(url) for v in first + rest] == ["/", "/a", "/b", "/a1"]
    assert {path for path, *_ in hits} - {"/favicon.ico"} == {"/robots.txt", "/b", "/a1"}


def test_page_limit_counts_failures(browser, tmp_path):
    with fake_site({"/": page("/x", "/y", "/z"), "/y": page()}) as (url, _):
        assert run(browser, url, tmp_path, max_pages=3) == [
            ("/", "scanned"), ("/x", "load_failed"), ("/y", "scanned")]


def test_robots_pages_are_reported_but_never_requested(browser, tmp_path):
    with fake_site({
        "/robots.txt": "User-agent: *\nDisallow: /private/", "/": page("/private/x", "/go"),
        "/private/x": page(), "/go": (302, {"Location": "/private/x"}, ""),
    }) as (url, hits):
        result = run(browser, url, tmp_path)
    assert result == [("/", "scanned"), ("/private/x", "skipped_robots"),
                      ("/private/x", "skipped_robots")]
    # Only the redirect reached it; the direct link was never followed.
    assert sum(path == "/private/x" for path, *_ in hits) == 1


def test_failures_are_never_reported_as_clean(browser, tmp_path):
    def slow():
        time.sleep(4)
        return page()

    with fake_site({
        "/": page("/500", "/data", "/slow", "/ok"), "/500": (500, {}, "oops"),
        "/data": (200, {"Content-Type": "text/plain"}, "hi"), "/slow": slow, "/ok": page(),
    }) as (url, _):
        visits = list(crawl(browser, url, tmp_path, delay=0, timeout=2, allow_private=True))
    assert [v.status for v in visits] == ["scanned", "load_failed", "load_failed", "timeout", "scanned"]
    assert all((v.scan is not None) == (v.status == "scanned") for v in visits)


def test_redirects(browser, tmp_path):
    with fake_site({"/": page()}) as (other, _), fake_site({
        "/": page("/old1", "/old2", "/away"), "/old1": (302, {"Location": "/new"}, ""),
        "/old2": (302, {"Location": "/new"}, ""), "/new": page(),
        "/away": (302, {"Location": other + "/"}, ""), "/moved": (302, {"Location": other + "/"}, ""),
    }) as (url, _):
        assert run(browser, url, tmp_path) == [
            ("/", "scanned"), ("/new", "scanned"), ("/away", "load_failed")]
        # A start page may move to another host: that host becomes the site.
        assert run(browser, url + "/moved", tmp_path) == [(other + "/", "scanned")]


def test_waits_between_pages_and_obeys_a_longer_crawl_delay(browser, tmp_path):
    with fake_site({"/": page("/a", "/b"), "/a": page(), "/b": page()}) as (url, hits):
        run(browser, url, tmp_path, delay=1.0)
    times = [at for path, at, _ in hits if path in ("/", "/a", "/b")]
    assert all(later - earlier > 0.9 for earlier, later in pairwise(times))

    waits = []
    with fake_site({"/robots.txt": "User-agent: *\nCrawl-delay: 20", "/": page("/a"),
                    "/a": page()}) as (url, _):
        run(browser, url, tmp_path, sleep=waits.append)
    assert len(waits) == 1 and 10 < waits[0] <= 20


def test_private_addresses_are_refused(browser, tmp_path, monkeypatch):
    with pytest.raises(Blocked):
        next(crawl(browser, "http://127.0.0.1:1/", tmp_path))
    with pytest.raises(Blocked):
        next(crawl(browser, "file:///C:/Windows/win.ini", tmp_path, allow_private=True))

    # Pretend one local server is public and another is private.
    with fake_site({"/secret": page(), "/x.js": ""}) as (private, private_hits):
        site = {"/go": (302, {"Location": private + "/secret"}, ""),
                "/": page("/go", body=f'<script src="{private}/x.js"></script>')}
        with fake_site(site) as (url, _):
            def check(target, allow_private=False):
                if not target.startswith(url + "/"):
                    check_address(target)

            monkeypatch.setattr(crawler, "check_address", check)
            visits = list(crawl(browser, url, tmp_path, delay=0, allow_private=True))
    assert [(v.status, v.detail) for v in visits] == [
        ("scanned", ""), ("load_failed", "redirects to a blocked address")]
    assert "/x.js" not in [path for path, *_ in private_hits]


def test_site_audit_uses_one_visit_per_page(browser, tmp_path):
    with fake_site({"/": page("/a"), "/a": page(body='<img src="/i.png">'),
                    "/i.png": (200, {"Content-Type": "image/png"}, "x")}) as (url, hits):
        results = list(audit_site(browser, url, mode="baseline", delay=0, allow_private=True))
    report = results[1][1]
    assert (report.violations_before, report.verified_fixes, report.violations_after) == (1, 1, 0)
    counts = Counter(path for path, *_ in hits if path != "/favicon.ico")
    assert counts == {"/robots.txt": 1, "/": 1, "/a": 1, "/i.png": 1}


def test_crawls_exactly_the_expected_pages_of_the_test_shop(browser, site_url, tmp_path):
    visits = crawl(browser, f"{site_url}/index.html", tmp_path, delay=0, allow_private=True)
    names = ("index", "pricing", "contact", "gallery", "blog", "about", "accessibility")
    assert Counter((v.url, v.status) for v in visits) == Counter([(f"{site_url}/{n}.html", "scanned") for n in names]
                                      + [(f"{site_url}/private/secret.html", "skipped_robots")])
