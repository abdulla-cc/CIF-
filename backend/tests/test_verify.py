import threading
from collections import Counter
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest
from playwright.sync_api import sync_playwright

from cif.eval.detection import SITE, serve
from cif.fix.verify import Fix, verify
from cif.scan.axe import open_page, scan_page


def fix(rule, target, *ops):
    return Fix(rule=rule, target=[target], patch={"operations": list(ops)})


GOOD_LOGO = fix("image-alt", "#logo",
                {"op": "set_attribute", "selector": "#logo", "name": "alt", "value": "Fernleaf"})


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser
        browser.close()


def statuses(result):
    return [r["status"] for r in result["results"]]


def test_known_outcomes_on_index_page(browser, site_url):
    result = verify(browser, f"{site_url}/index.html", [
        GOOD_LOGO,
        # wrong fix: #888 on white is 3.5:1, still below 4.5:1
        fix("color-contrast", "#intro",
            {"op": "set_style", "selector": "#intro", "property": "color", "value": "#888"}),
        # fixes the heading level but leaves the heading empty
        fix("heading-order", "#news-heading",
            {"op": "replace_html", "selector": "#news-heading", "html": '<h2 id="news-heading"></h2>'}),
        # hides the problem instead of fixing it
        fix("link-name", "#cart-link",
            {"op": "set_style", "selector": "#cart-link", "property": "display", "value": "none"}),
        fix("link-name", "#cart-link",
            {"op": "set_attribute", "selector": "#cart-lnk", "name": "aria-label", "value": "Cart"}),
        fix("link-name", "#cart-link",
            {"op": "insert_html", "selector": "#cart-link", "position": "afterbegin",
             "html": "<script>alert(1)</script>"}),
        # there is no image-alt violation on #intro
        fix("image-alt", "#intro",
            {"op": "set_attribute", "selector": "#intro", "name": "alt", "value": "x"}),
    ])
    assert statuses(result) == ["verified", "still_failing", "introduced_new", "rejected_unsafe",
                                "patch_not_applied", "rejected_unsafe", "not_verifiable"]
    assert "empty-heading" in result["results"][2]["detail"]


def test_page_level_and_js_rendered_fixes(browser, site_url):
    about = verify(browser, f"{site_url}/about.html", [
        fix("document-title", "html", {"op": "set_title", "title": "About us - Fernleaf"})])
    pricing = verify(browser, f"{site_url}/pricing.html", [
        fix("button-name", "#share-btn",
            {"op": "set_attribute", "selector": "#share-btn", "name": "aria-label", "value": "Share"})])
    assert statuses(about) == statuses(pricing) == ["verified"]


def test_all_verified_fixes_together_reduce_violations(browser, site_url):
    result = verify(browser, f"{site_url}/index.html", [
        GOOD_LOGO,
        fix("link-name", "#cart-link",
            {"op": "set_attribute", "selector": "#cart-link", "name": "aria-label", "value": "Cart"}),
    ])
    assert statuses(result) == ["verified", "verified"]
    assert result["violations_after_all_verified_fixes"] == result["violations_before"] - 2


def test_flaky_violations_are_neither_targets_nor_blamed(browser, tmp_path):
    # Every 20 ms the page swaps its unnamed button for a new one with a new id, so no button
    # exists during both baseline axe runs: its button-name violation is unstable.
    (tmp_path / "flaky.html").write_text(
        '<!doctype html><html lang="en"><head><title>t</title></head><body><main><h1>t</h1>'
        '<img id="pic" src="x.png"><div id="slot"></div></main><script>let i = 0;'
        'setInterval(() => { const b = document.createElement("button"); b.id = "b" + i++;'
        ' document.getElementById("slot").replaceChildren(b); }, 20);</script></body></html>',
        encoding="utf-8")
    with serve(tmp_path) as url:
        result = verify(browser, f"{url}/flaky.html", [
            fix("image-alt", "#pic",
                {"op": "set_attribute", "selector": "#pic", "name": "alt", "value": "Photo"}),
            fix("button-name", "#b0",
                {"op": "set_attribute", "selector": "#b0", "name": "aria-label", "value": "x"}),
        ])
    assert any(rule == "button-name" for rule, _ in result["unstable"])
    assert statuses(result) == ["verified", "not_verifiable"]


def test_real_site_is_visited_once_per_resource(browser):
    hits = Counter()

    class Counting(SimpleHTTPRequestHandler):
        def do_GET(self):
            hits[self.path] += 1
            super().do_GET()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Counting, directory=SITE))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        verify(browser, f"http://127.0.0.1:{server.server_port}/index.html", [GOOD_LOGO] * 3)
    finally:
        server.shutdown()
        server.server_close()

    assert hits["/index.html"] == 1
    assert hits and max(hits.values()) == 1  # 3 fixes + combined pass, yet one fetch per resource


def test_elements_without_ids_can_be_verified(browser, tmp_path):
    # Real pages rarely have ids. axe builds a name from attributes, so any marker the verifier
    # wrote into the page would end up in that name and match nothing on a fresh copy.
    cell = '<td><font color="#999999"><b>text</b></font></td><td><a href="/x"><img src="i.png"></a></td>'
    (tmp_path / "plain.html").write_text(
        '<!doctype html><html lang="en"><head><title>t</title></head><body><main><h1>t</h1>'
        f"<table><tr>{cell}</tr><tr>{cell}</tr></table></main></body></html>", encoding="utf-8")
    with serve(tmp_path) as url:
        page = open_page(browser, f"{url}/plain.html")
        scan = scan_page(page)
        page.context.close()
        targets = {r["rule"]: [n["target"] for n in r["nodes"]] for r in scan["violations"]}
        fixes = [
            Fix(rule=rule, target=target, patch={"operations": [
                {"op": "set_style", "selector": target[0], "property": "color", "value": "#000"}
                if rule == "color-contrast" else
                {"op": "set_attribute", "selector": target[0], "name": "aria-label", "value": "More"}]})
            for rule in ("color-contrast", "link-name") for target in targets[rule]]
        result = verify(browser, f"{url}/plain.html", fixes)
    assert len(fixes) == 4
    assert statuses(result) == ["verified"] * 4
