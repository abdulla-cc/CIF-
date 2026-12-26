"""Run axe-core on a web page inside headless Chromium."""

from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Page, sync_playwright

AXE_JS = (Path(__file__).parent / "vendor" / "axe.min.js").read_text(encoding="utf-8")
WCAG_TAGS = {"wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"}
RUN_OPTIONS = {"runOnly": {"type": "tag", "values": [*sorted(WCAG_TAGS), "best-practice"]}}
# Internal to axe, which is why the vendored version is pinned; test_scan checks it still works.
IMPACTS_JS = "Object.fromEntries(axe._audit.rules.map(r => [r.id, r.impact]))"


def _rule(result: dict) -> dict:
    return {
        "rule": result["id"],
        "group": "wcag" if WCAG_TAGS & set(result["tags"]) else "best-practice",
        "impact": result["impact"],
        "help": result["help"],
        "help_url": result["helpUrl"],
        "nodes": [
            {"target": n["target"], "html": n["html"], "summary": n.get("failureSummary")}
            for n in result["nodes"]
        ],
    }


def _checks(raw: dict, impacts: dict[str, str]) -> list[dict]:
    """One outcome per WCAG rule that applies to the page. axe lists a rule under several headings
    when its elements differ, so the worst one wins. Passed rules have no impact in axe's results,
    so every rule gets the fixed impact from its definition."""
    outcomes = {}
    for heading, outcome in (("passes", "passed"), ("incomplete", "undecided"),
                             ("violations", "failed")):
        for result in raw[heading]:
            if WCAG_TAGS & set(result["tags"]):
                outcomes[result["id"]] = outcome
    return [{"rule": rule, "impact": impacts[rule], "outcome": outcome}
            for rule, outcome in sorted(outcomes.items())]


def scan_page(page: Page) -> dict:
    """Run axe on an already-loaded page (axe must have been added as an init script)."""
    raw = page.evaluate("options => axe.run(document, options)", RUN_OPTIONS)
    return {
        "url": raw["url"],
        "axe_version": raw["testEngine"]["version"],
        "violations": [_rule(r) for r in raw["violations"]],
        "incomplete": [_rule(r) for r in raw["incomplete"]],
        "checks": _checks(raw, page.evaluate(IMPACTS_JS)),
    }


def new_page(browser, url: str, offline: bool = False, har: Path | None = None,
             record_har: bool = False, user_agent: str | None = None) -> Page:
    """A blank page with axe injected. With har: record responses to it, or replay from it.

    A recording is only written to disk when the page's context is closed.
    """
    # Init scripts run in every frame and are not blocked by a site's Content Security Policy.
    context = browser.new_context(user_agent=user_agent)
    context.add_init_script(script=AXE_JS)
    if har:
        context.route_from_har(har, update=record_har, update_content="embed", not_found="abort")
    if offline:  # only the page's own host may be requested
        host = urlsplit(url).netloc
        context.route(
            "**/*",
            lambda route: route.continue_()
            if urlsplit(route.request.url).netloc == host
            else route.abort(),
        )
    return context.new_page()


def open_page(browser, url: str, **options) -> Page:
    page = new_page(browser, url, **options)
    page.goto(url, wait_until="load")
    return page


def scan_url(url: str) -> dict:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            return scan_page(open_page(browser, url))
        finally:
            browser.close()
