"""The core CIF audit pipeline: scan, explain, propose fixes, verify, and report."""

import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

from playwright.sync_api import sync_playwright

from cif.crawl.crawler import PageVisit, crawl
from cif.fix.baseline import baseline_fix
from cif.fix.generator import explain_rule, propose_fixes_for_rule, verify_with_retry
from cif.fix.verify import Fix, verify
from cif.llm.base import Client, LLMError, QuotaExhausted
from cif.llm.prompts import ElementFix
from cif.pipeline.models import ManualReviewItem, NodeReport, PageReport, RuleReport
from cif.scan.axe import open_page, scan_page
from cif.score import score


def _run_audit(
    browser,
    url: str,
    client: Client | None = None,
    mode: Literal["llm", "baseline", "scan_only"] = "llm",
    allow_retry: bool = True,
    visit: PageVisit | None = None,
) -> PageReport:
    # 1. Scan page, unless the crawler already did during its single visit
    recording = visit.recording if visit else None
    if visit:
        scan = visit.scan
    else:
        page = open_page(browser, url)
        scan = scan_page(page)
        page.context.close()

    violations = scan["violations"]
    incomplete = scan["incomplete"]
    rule_map = {r["rule"]: r for r in violations}

    # 2. Explanations & fix proposals
    rule_explanations = {}
    proposed_fixes: list[ElementFix] = []

    if mode == "llm" and client:
        for rule in violations:
            rule_id = rule["rule"]
            try:
                rule_explanations[rule_id] = explain_rule(rule, client)
            except QuotaExhausted:
                raise
            except LLMError:
                pass  # the report keeps axe's own help text
            fixes = propose_fixes_for_rule(url, rule, client)
            proposed_fixes.extend(fixes)
    elif mode == "baseline":
        for rule in violations:
            rule_id = rule["rule"]
            for node in rule.get("nodes", []):
                patch = baseline_fix(rule_id, node.get("target", []), node.get("html", ""))
                if patch:
                    proposed_fixes.append(
                        ElementFix(
                            target=node.get("target", []),
                            explanation=f"Template baseline fix for {rule_id}",
                            patch=patch,
                        )
                    )

    # 3. Verification
    verification_results = {}
    violations_before = sum(len(r["nodes"]) for r in violations)
    violations_after = violations_before
    verified_count = 0
    unstable: list = []

    if proposed_fixes and mode in ("llm", "baseline"):
        if mode == "llm":
            verif_out = verify_with_retry(
                browser,
                url,
                proposed_fixes,
                rule_map,
                client=client if allow_retry else None,
                recording=recording,
            )
        else:
            # Baseline: plain verification without LLM retry
            fix_objs = [Fix(rule="", target=f.target, patch=f.patch) for f in proposed_fixes]
            for f in fix_objs:
                for rule_id, rdata in rule_map.items():
                    if any(n.get("target") == f.target for n in rdata.get("nodes", [])):
                        f.rule = rule_id
                        break
            verif_out = verify(browser, url, fix_objs, recording=recording)
            # Reconstruct details
            for r, orig in zip(verif_out["results"], proposed_fixes):
                r["explanation"] = orig.explanation
                r["patch"] = orig.patch
                r["retried"] = False

        violations_before = verif_out["violations_before"]
        violations_after = verif_out["violations_after_all_verified_fixes"]
        unstable = verif_out.get("unstable", [])
        for r in verif_out["results"]:
            key = (r["rule"], tuple(r["target"]))
            verification_results[key] = r
            if r["status"] == "verified":
                verified_count += 1

    # 4. Construct RuleReports
    rule_reports = []
    for rule in violations:
        rule_id = rule["rule"]
        node_reports = []
        for node in rule.get("nodes", []):
            target = node.get("target", [])
            key = (rule_id, tuple(target))
            verif = verification_results.get(key)
            if verif:
                nr = NodeReport(
                    target=target,
                    html=node.get("html", ""),
                    summary=node.get("summary"),
                    fix_explanation=verif.get("explanation"),
                    patch=verif.get("patch"),
                    status=verif.get("status", "unverified"),
                    status_detail=verif.get("detail"),
                    retried=verif.get("retried", False),
                )
            else:
                nr = NodeReport(
                    target=target,
                    html=node.get("html", ""),
                    summary=node.get("summary"),
                    status="no_fix_proposed",
                )
            node_reports.append(nr)

        rule_reports.append(
            RuleReport(
                rule=rule_id,
                group=rule.get("group", "wcag"),
                impact=rule.get("impact"),
                help=rule.get("help", ""),
                help_url=rule.get("help_url", ""),
                explanation=rule_explanations.get(rule_id),
                nodes=node_reports,
            )
        )

    # 5. Manual review items
    review_items = [
        ManualReviewItem(
            rule=inc["rule"],
            group=inc.get("group", "wcag"),
            impact=inc.get("impact"),
            help=inc.get("help", ""),
            help_url=inc.get("help_url", ""),
            nodes=inc.get("nodes", []),
        )
        for inc in incomplete
    ]

    return PageReport(
        url=url,
        axe_version=scan["axe_version"],
        model=client.provider.model if mode == "llm" and client else None,
        score=score(scan["checks"]),
        violations_before=violations_before,
        violations_after=violations_after,
        verified_fixes=verified_count,
        unstable_violations=unstable,
        rules=rule_reports,
        needs_review=review_items,
    )


def audit_page(
    url: str,
    browser=None,
    client: Client | None = None,
    mode: Literal["llm", "baseline", "scan_only"] = "llm",
    allow_retry: bool = True,
) -> PageReport:
    """Run an end-to-end CIF audit on a page URL."""
    if browser:
        return _run_audit(browser, url, client=client, mode=mode, allow_retry=allow_retry)

    with sync_playwright() as playwright:
        b = playwright.chromium.launch()
        try:
            return _run_audit(b, url, client=client, mode=mode, allow_retry=allow_retry)
        finally:
            b.close()


def audit_site(
    browser,
    start_url: str,
    client: Client | None = None,
    mode: Literal["llm", "baseline", "scan_only"] = "llm",
    **crawl_options,
) -> Iterator[tuple[PageVisit, PageReport | None]]:
    """Crawl a site and audit each page from the recording of its single visit.

    Pages that could not be scanned come back with their status and no report, never as clean.
    """
    with tempfile.TemporaryDirectory() as folder:
        for visit in crawl(browser, start_url, Path(folder), **crawl_options):
            report = None
            if visit.status == "scanned":
                report = _run_audit(browser, visit.url, client=client, mode=mode, visit=visit)
            yield visit, report
