"""Polite breadth-first crawl of one site. Each page is visited once: scanned and recorded."""

import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from cif.crawl.rules import USER_AGENT, Blocked, Robots, check_address, normalise, origin
from cif.scan.axe import new_page, scan_page

BROWSER_AGENT = f"Mozilla/5.0 (compatible; {USER_AGENT})"
NOT_PAGES = (".pdf", ".zip", ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".mp3", ".mp4",
             ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".css", ".js", ".xml", ".json")
LINKS_JS = "els => els.map(e => e.href).filter(h => typeof h === 'string')"


@dataclass
class PageVisit:
    url: str  # after redirects
    depth: int
    status: Literal["scanned", "skipped_robots", "load_failed", "timeout"]
    detail: str = ""
    scan: dict | None = None
    recording: Path | None = None  # HAR file of the visit
    requested_url: str = ""  # before redirects
    links: list[str] = field(default_factory=list)  # pages to visit next


def crawl(browser, start_url: str, folder: Path, max_depth: int = 2, max_pages: int = 10,
          delay: float = 1.0, timeout: float = 30.0, allow_private: bool = False,
          under: str = "/", resume: Iterable[PageVisit] = (),
          sleep: Callable[[float], None] = time.sleep) -> Iterator[PageVisit]:
    """Yield one PageVisit per page. max_pages counts pages requested, including failures.

    under limits the crawl to one folder of the site, e.g. "/docs/". resume takes the pages an
    interrupted crawl already yielded: they are followed again but neither requested nor yielded.
    """
    start = normalise(start_url)
    if start is None:
        raise Blocked(f"not a crawlable URL: {start_url}")
    if not urlsplit(start).path.startswith(under):
        raise ValueError(f"the start page is not under {under}")
    check_address(start, allow_private)

    robots = Robots(start, allow_private)
    site = origin(start)
    known = {visit.requested_url: visit for visit in resume}
    queue, queued = deque([(start, 0)]), {start}
    done: set[str] = set()  # final URLs, so two links redirecting to one page count once
    requested, last = 0, None

    while queue and requested < max_pages:
        url, depth = queue.popleft()
        if url in done:
            continue
        if not robots.allows(url):
            if url not in known:
                yield PageVisit(url, depth, "skipped_robots", "disallowed by robots.txt",
                                requested_url=url)
            continue

        requested += 1
        if url in known:
            visit = known[url]
            if visit.status == "scanned" and url == start and origin(visit.url) != site:
                site, robots = origin(visit.url), Robots(visit.url, allow_private)
        else:
            if last is not None:
                wait = max(delay, robots.delay) - (time.monotonic() - last)
                if wait > 0:
                    sleep(wait)
            last = time.monotonic()
            visit = _visit(browser, url, depth, folder / f"page{requested}.har", timeout, allow_private)

            problem = None
            if visit.status == "scanned" and origin(visit.url) != site:
                if url == start:  # e.g. example.com -> www.example.com: that is the site to crawl
                    site, robots = origin(visit.url), Robots(visit.url, allow_private)
                else:
                    problem = PageVisit(url, depth, "load_failed",
                                        f"redirects to another site: {visit.url}")
            if visit.status == "scanned" and problem is None:
                if not urlsplit(visit.url).path.startswith(under):
                    problem = PageVisit(url, depth, "load_failed", f"redirects outside {under}")
                elif visit.url in done:
                    continue
                elif not robots.allows(visit.url):
                    problem = PageVisit(visit.url, depth, "skipped_robots",
                                        "redirects to a page disallowed by robots.txt")
            visit = problem or visit
            visit.requested_url = url
            visit.links = [t for t in dict.fromkeys(map(normalise, visit.links))
                           if t and origin(t) == site and urlsplit(t).path.startswith(under)
                           and not urlsplit(t).path.lower().endswith(NOT_PAGES)]
            yield visit

        done |= {url, visit.url}
        if depth < max_depth:
            for link in visit.links:
                if link not in queued:
                    queued.add(link)
                    queue.append((link, depth + 1))


def _visit(browser, url: str, depth: int, har: Path, timeout: float,
           allow_private: bool) -> PageVisit:
    def failed(status, detail):
        return PageVisit(url, depth, status, detail)

    checked: dict[tuple[str, str], bool] = {}

    def allowed(target: str) -> bool:
        if not target.startswith(("http:", "https:")):
            return True  # data: and blob: never leave the browser
        key = origin(target)
        if key not in checked:
            try:
                check_address(target, allow_private)
                checked[key] = True
            except Blocked:
                checked[key] = False
        return checked[key]

    page = new_page(browser, url, har=har, record_har=True, user_agent=BROWSER_AGENT)
    try:
        page.context.route("**/*", lambda r: r.fallback() if allowed(r.request.url) else r.abort())
        page.set_default_timeout(timeout * 1000)
        response = page.goto(url, wait_until="load")
        if response is None:
            return failed("load_failed", "no response")
        # shortcut: the browser follows redirects itself, so a redirect to a private address is
        # requested before we see it; its content is dropped here, but a public service needs a
        # filtering proxy.
        hop = response.request
        while hop:
            if not allowed(hop.url):
                return failed("load_failed", "redirects to a blocked address")
            hop = hop.redirected_from
        if not response.ok:
            return failed("load_failed", f"HTTP {response.status}")
        kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if kind not in ("text/html", "application/xhtml+xml"):
            return failed("load_failed", f"not a web page: {kind or 'no content type'}")
        final = normalise(page.url)
        if final is None:
            return failed("load_failed", "page moved to an unsupported address")
        scan = scan_page(page)
        links = page.eval_on_selector_all("a[href], area[href]", LINKS_JS)
        return PageVisit(final, depth, "scanned", scan=scan, recording=har, links=links)
    except PlaywrightTimeout:
        return failed("timeout", f"not loaded within {timeout:g} s")
    except PlaywrightError as e:
        return failed("load_failed", str(e).splitlines()[0])
    finally:
        page.context.close()  # also writes the recording
