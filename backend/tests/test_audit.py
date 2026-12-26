import json

from cif.eval.detection import serve
from cif.llm.base import Client
from cif.llm.fake import FakeProvider
from cif.pipeline.audit import audit_page
from cif.pipeline.models import PageReport


def test_audit_page_scan_only():
    with serve() as site_url:
        report = audit_page(f"{site_url}/index.html", mode="scan_only")
        assert isinstance(report, PageReport)
        assert report.violations_before > 0
        assert report.violations_after == report.violations_before
        assert report.verified_fixes == 0
        assert len(report.rules) > 0


def test_audit_page_baseline():
    with serve() as site_url:
        report = audit_page(f"{site_url}/index.html", mode="baseline")
        assert isinstance(report, PageReport)
        assert report.violations_before > 0
        assert report.verified_fixes > 0
        assert report.violations_after < report.violations_before


def test_audit_page_llm_with_fake_provider():
    explanation_json = json.dumps({
        "summary": "Rule explanation summary.",
        "why_it_matters": "Affects users relying on assistive tech.",
    })
    fixes_json = json.dumps({
        "fixes": [
            {
                "target": ["#logo"],
                "explanation": "Add alt='Fernleaf Logo'",
                "patch": {
                    "operations": [
                        {"op": "set_attribute", "selector": "#logo", "name": "alt", "value": "Fernleaf Logo"}
                    ]
                },
            }
        ]
    })
    # FakeProvider script: repeat explanation and fixes for rules encountered
    script = [explanation_json, fixes_json] * 10
    client = Client(FakeProvider(*script))

    with serve() as site_url:
        report = audit_page(f"{site_url}/index.html", client=client, mode="llm")
        assert isinstance(report, PageReport)
        assert report.violations_before > 0
        # Check that explanations are attached
        has_explanation = any(r.explanation is not None for r in report.rules)
        assert has_explanation
        # Check that at least the #logo fix was verified
        assert report.verified_fixes >= 1



def test_report_carries_a_score_for_the_page_as_found(browser, site_url):
    flawed = audit_page(f"{site_url}/index.html", browser, mode="baseline").score
    clean = audit_page(f"{site_url}/accessibility.html", browser, mode="scan_only").score

    assert 0 < flawed.value < 100
    assert flawed.value == 100 * flawed.passed_weight // (flawed.passed_weight + flawed.failed_weight)
    assert clean.value == 100
