from cif.scan.axe import IMPACTS_JS, open_page, scan_page, scan_url


def _flagged(result: dict) -> set[tuple[str, str]]:
    return {
        (rule["rule"], node["target"][-1])
        for rule in result["violations"]
        for node in rule["nodes"]
    }


def test_clean_page_has_no_violations(site_url):
    result = scan_url(f"{site_url}/accessibility.html")

    assert result["violations"] == []
    assert result["axe_version"] == "4.14.0"


def test_scanner_sees_javascript_rendered_dom(site_url):
    # #share-btn does not exist in pricing.html's source; JavaScript adds it after load.
    assert ("button-name", "#share-btn") in _flagged(scan_url(f"{site_url}/pricing.html"))


def test_support_pages_inside_iframes_add_no_violations(site_url):
    flagged = _flagged(scan_url(f"{site_url}/gallery.html"))

    assert ("frame-title", "#store-map") in flagged
    assert not any(rule == "landmark-unique" for rule, _ in flagged)


def test_every_wcag_rule_gets_one_outcome_and_an_impact(browser, site_url):
    page = open_page(browser, f"{site_url}/index.html")
    result = scan_page(page)
    impacts = page.evaluate(IMPACTS_JS)
    page.context.close()

    outcomes = {c["rule"]: c["outcome"] for c in result["checks"]}
    assert len(outcomes) == len(result["checks"])
    # Some links pass and one fails: the rule fails.
    assert outcomes["link-name"] == outcomes["image-alt"] == "failed"
    assert outcomes["document-title"] == "passed"
    assert "heading-order" not in outcomes  # best practice, not WCAG
    assert {r["rule"] for r in result["violations"] if r["group"] == "wcag"} == {
        rule for rule, outcome in outcomes.items() if outcome == "failed"}
    assert set(impacts.values()) == {"critical", "serious", "moderate", "minor"}


def test_rule_with_undecided_elements_is_undecided_not_passed(browser, site_url):
    page = open_page(browser, f"{site_url}/index.html")
    page.set_content("""<html lang="en"><title>t</title><p>Plain text</p>
        <p style="background-image: url(data:image/gif;base64,R0lGODlhAQABAAAAACw=)">On image</p>""")
    checks = {c["rule"]: c["outcome"] for c in scan_page(page)["checks"]}
    page.context.close()

    assert checks["color-contrast"] == "undecided"
