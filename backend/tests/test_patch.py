import pytest
from playwright.sync_api import sync_playwright
from pydantic import ValidationError

from cif.fix.patch import Patch, UnsafePatch, apply_patch, check_safety

PAGE = """<!doctype html><html lang="en"><head><title>t</title></head><body><main>
<img id="logo" src="x.png" data-cif-id="v1">
<input id="email" data-cif-id="v2">
<a id="hidden-link" href="#" aria-hidden="true" data-cif-id="v3">x</a>
<p id="other">text</p>
</main></body></html>"""


def patch(*ops):
    return Patch(operations=list(ops))


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser
        browser.close()


def run(browser, p: Patch) -> tuple[dict, object]:
    page = browser.new_page()
    page.set_content(PAGE)
    result = apply_patch(page, p)
    return result, page


# ---- shape: malformed patches are rejected by Pydantic -------------------------------------------

def test_malformed_patches_are_rejected():
    with pytest.raises(ValidationError):
        Patch(operations=[])                                        # empty patch
    with pytest.raises(ValidationError):
        patch({"op": "delete_element", "selector": "#logo"})        # no delete operation exists
    with pytest.raises(ValidationError):
        patch({"op": "set_attribute", "selector": "#logo", "name": "alt"})  # missing value
    with pytest.raises(ValidationError):
        patch({"op": "set_style", "selector": "#x", "property": "x;display", "value": "none"})


# ---- safety: well-formed but dangerous patches are refused ---------------------------------------

@pytest.mark.parametrize("op", [
    {"op": "set_attribute", "selector": "#x", "name": "onclick", "value": "alert(1)"},
    {"op": "set_attribute", "selector": "#x", "name": "href", "value": " java\tscript:alert(1)"},
    {"op": "set_attribute", "selector": "#x", "name": "data-cif-id", "value": "v9"},
    {"op": "insert_html", "selector": "#x", "position": "afterend", "html": "<script>x()</script>"},
    {"op": "insert_html", "selector": "#x", "position": "afterend", "html": "<img src=x onerror=x()>"},
    {"op": "replace_html", "selector": "#x", "html": "<iframe src='https://example.com'></iframe>"},
], ids=["event-handler", "javascript-url", "our-stamp", "script", "onerror", "iframe"])
def test_unsafe_patches_are_refused(op):
    with pytest.raises(UnsafePatch):
        check_safety(patch(op))


def test_safe_patch_passes_safety_check():
    check_safety(patch(
        {"op": "set_attribute", "selector": "#logo", "name": "alt", "value": "Fernleaf logo"},
        {"op": "insert_html", "selector": "#email", "position": "beforebegin",
         "html": '<label for="email">Email</label>'},
    ))


# ---- applier ----------------------------------------------------------------------------------------

def test_applies_every_operation(browser):
    result, page = run(browser, patch(
        {"op": "set_attribute", "selector": "#logo", "name": "alt", "value": "Fernleaf logo"},
        {"op": "insert_html", "selector": "#email", "position": "beforebegin",
         "html": '<label for="email">Email</label>'},
        {"op": "set_text", "selector": "#other", "text": "new text"},
        {"op": "set_style", "selector": "#other", "property": "color", "value": "#000"},
        {"op": "set_title", "title": "Fernleaf"},
        {"op": "replace_html", "selector": "#hidden-link", "html": '<a id="fixed" href="#">x</a>'},
    ))
    assert result == {"kind": "applied"}
    assert page.get_attribute("#logo", "alt") == "Fernleaf logo"
    assert page.inner_text("label[for=email]") == "Email"
    assert page.title() == "Fernleaf"
    assert page.get_attribute("#fixed", "data-cif-id") == "v3"  # replacement keeps the stamp


def test_selector_must_match_exactly_one_element(browser):
    assert run(browser, patch(
        {"op": "set_text", "selector": "#missing", "text": "x"}))[0]["kind"] == "not_applied"
    assert run(browser, patch(
        {"op": "set_text", "selector": "main *", "text": "x"}))[0]["kind"] == "not_applied"


@pytest.mark.parametrize("op", [
    {"op": "set_style", "selector": "#logo", "property": "display", "value": "none"},
    {"op": "set_style", "selector": "main", "property": "visibility", "value": "hidden"},
    {"op": "set_attribute", "selector": "#email", "name": "aria-hidden", "value": "true"},
    {"op": "set_attribute", "selector": "main", "name": "inert", "value": ""},
    {"op": "replace_html", "selector": "main", "html": "<main>gone</main>"},  # removes stamped children
], ids=["display-none", "hidden-ancestor", "aria-hidden", "inert-ancestor", "removed"])
def test_hiding_a_flagged_element_is_unsafe(browser, op):
    assert run(browser, patch(op))[0]["kind"] == "unsafe"


def test_element_already_hidden_may_stay_hidden(browser):
    # axe's own advice for aria-hidden-focus: keep it hidden, remove focusability.
    result, _ = run(browser, patch(
        {"op": "set_attribute", "selector": "#hidden-link", "name": "tabindex", "value": "-1"}))
    assert result == {"kind": "applied"}
