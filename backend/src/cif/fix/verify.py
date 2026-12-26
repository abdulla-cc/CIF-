"""Verify fixes: apply each patch to a fresh copy of the page and re-run axe on the whole page.

Statuses:
  verified           the target violation is gone and no new violation appeared
  still_failing      the target violation is still there
  introduced_new     the target is gone but a new violation appeared
  patch_not_applied  a selector matched nothing (or several elements), or the patch was invalid
  rejected_unsafe    the patch could run code, or it hid/removed a flagged element
  not_verifiable     the target violation is not (stably) present on the page
"""

import json
import tempfile
from pathlib import Path

from pydantic import BaseModel

from cif.fix.patch import Patch, UnsafePatch, apply_patch, check_safety
from cif.scan.axe import RUN_OPTIONS, open_page

# Run axe and name each flagged node by its stamp if it has one, else by its axe target.
IDENTIFY_JS = """async (options) => {
  const result = await axe.run(document, options);
  return result.violations.flatMap(v => v.nodes.map(n => {
    const el = n.target.length === 1 ? document.querySelector(n.target[0]) : null;
    return [v.id, el?.dataset.cifId ?? JSON.stringify(n.target)];
  }));
}"""

# Baseline runs: number each flagged element so the same element is recognised in the next run.
# axe's selectors are not identities: plain "button" can name a different button each time.
PROBE_JS = """async (options) => {
  // In memory only: axe would build a marker attribute into its selectors.
  const seen = window.__cifSeen ??= new Map();
  const result = await axe.run(document, options);
  return result.violations.flatMap(v => v.nodes.map(n => {
    const target = JSON.stringify(n.target);
    const el = n.target.length === 1 ? document.querySelector(n.target[0]) : null;
    if (!el) return [v.id, target, target];
    if (!seen.has(el)) seen.set(el, "p" + seen.size);
    return [v.id, seen.get(el), target];
  }));
}"""

STAMP_JS = """(stamps) => {
  for (const [target, id] of stamps) {
    const el = document.querySelector(JSON.parse(target)[0]);
    if (el) el.dataset.cifId = id;
  }
}"""


class Fix(BaseModel):
    rule: str
    target: list[str]  # the axe target of the violating node
    patch: Patch


def _identify(page) -> set[tuple[str, str]]:
    return {tuple(x) for x in page.evaluate(IDENTIFY_JS, RUN_OPTIONS)}


def _probe(page) -> dict[tuple[str, str], str]:
    """{(rule, element identity): axe target} for one axe run on the live page."""
    return {(rule, ident): target for rule, ident, target in page.evaluate(PROBE_JS, RUN_OPTIONS)}


def verify(browser, url: str, fixes: list[Fix], stability_gap_ms: int = 1000,
           recording: Path | None = None) -> dict:
    """With recording (a HAR of this URL) the real site is not contacted at all."""
    with tempfile.TemporaryDirectory() as tmp:
        har = recording or Path(tmp) / "page.har"

        page = open_page(browser, url, har=har, record_har=recording is None)  # the only real visit
        first = _probe(page)
        page.wait_for_timeout(stability_gap_ms)  # lets carousels and timers change the page
        second = _probe(page)
        page.context.close()  # writes a new recording

        # Stable = the same element flagged for the same rule in both runs.
        stable = {(rule, first[(rule, ident)]) for rule, ident in first.keys() & second.keys()}
        changed = first.keys() ^ second.keys()
        unstable = {(rule, first.get((rule, ident)) or second[(rule, ident)])
                    for rule, ident in changed}
        flaky_rules = {rule for rule, _ in changed}
        stamps = {t: f"v{i}" for i, t in enumerate(sorted({t for _, t in stable}))
                  if len(json.loads(t)) == 1}  # nodes inside iframes cannot be stamped
        baseline = {(rule, stamps.get(t, t)) for rule, t in stable}

        def patched(patches: list[Patch]) -> tuple[list[dict], set[tuple[str, str]]]:
            page = open_page(browser, url, har=har)  # replayed from the recording
            page.evaluate(STAMP_JS, list(stamps.items()))
            outcomes = [apply_patch(page, p) for p in patches]
            after = _identify(page)
            page.context.close()
            return outcomes, after

        results = []
        for fix in fixes:
            target = json.dumps(fix.target)
            entry = {"rule": fix.rule, "target": fix.target}
            if (fix.rule, target) not in stable or target not in stamps:
                results.append(entry | {"status": "not_verifiable",
                                        "detail": "violation not stably present on the page"})
                continue
            try:
                check_safety(fix.patch)
            except UnsafePatch as e:
                results.append(entry | {"status": "rejected_unsafe", "detail": str(e)})
                continue

            [outcome], after = patched([fix.patch])
            if outcome["kind"] != "applied":
                status = "rejected_unsafe" if outcome["kind"] == "unsafe" else "patch_not_applied"
                results.append(entry | {"status": status, "detail": outcome["message"]})
                continue
            # A rule that was already flaky before the patch cannot be blamed on it.
            new = sorted(k for k in after - baseline if k[0] not in flaky_rules)
            if (fix.rule, stamps[target]) in after:
                results.append(entry | {"status": "still_failing", "detail": "violation still reported"})
            elif new:
                results.append(entry | {"status": "introduced_new", "detail": f"new: {new}"})
            else:
                results.append(entry | {"status": "verified"})

        verified = [f.patch for f, r in zip(fixes, results) if r["status"] == "verified"]
        combined_after = len(patched(verified)[1]) if verified else len(baseline)

    return {
        "url": url,
        "violations_before": len(baseline),
        "violations_after_all_verified_fixes": combined_after,
        "unstable": sorted(unstable),
        "results": results,
    }
