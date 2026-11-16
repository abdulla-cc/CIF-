"""Detection on the GOV.UK accessibility-tool-audit benchmark (142 barriers, one per page).

A barrier counts as found only if axe reports a violation, not also on the control page, from a
rule that eval/govuk/adjudication.json lists as relevant to that barrier.

Usage: python -m cif.eval.govuk   (writes eval/results/detection_govuk.json)
"""

import html
import json
import re
import subprocess
from collections import Counter
from datetime import date

from playwright.sync_api import sync_playwright

from cif.eval.detection import REPO, serve
from cif.scan.axe import open_page, scan_page

BENCH = REPO / "eval" / "govuk"
RESULTS = REPO / "eval" / "results" / "detection_govuk.json"
TITLE = re.compile(r"<title>Accessibility tools audit test - (.+?) - GDS accessibility team</title>")
THEIR_AXE = {"error": "found", "manual": "review", "notfound": "missed"}  # their 2018 labels


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def barriers() -> list[dict]:
    """One entry per test page, joined to its tests.json record via the page title and category."""
    tests = json.loads((BENCH / "tests.json").read_text(encoding="utf-8"))
    out = []
    for path in sorted((BENCH / "tests").glob("*.html")):
        name = html.unescape(TITLE.search(path.read_text(encoding="utf-8")).group(1))
        category = next(c for c in tests if path.name.startswith(_slug(c) + "-") and name in tests[c])
        out.append({"page": f"tests/{path.name}", "category": category, "name": name,
                    "axe_2018": THEIR_AXE[tests[category][name]["results"]["axe"]]})
    return out


def _findings(scan: dict, kind: str) -> set[tuple[str, str]]:
    return {(r["rule"], json.dumps(n["target"])) for r in scan[kind] for n in r["nodes"]}


def classify(item: dict, adjudication: dict) -> str:
    if item["page"] in adjudication["excluded"]:
        return "excluded"
    if not (item["found_rules"] or item["review_rules"]):
        return "missed"
    verdict = adjudication["verdicts"].get(item["page"])
    if verdict is None or set(verdict["rules_fired"]) != set(item["found_rules"] + item["review_rules"]):
        # New or changed findings (e.g. after an axe upgrade) must be judged by a person first.
        raise ValueError(f"Unadjudicated findings on {item['page']}: "
                         f"{item['found_rules'] + item['review_rules']}")
    relevant = set(verdict["relevant_rules"])
    if relevant & set(item["found_rules"]):
        return "found"
    return "review" if relevant & set(item["review_rules"]) else "missed"


def evaluate(site_url: str) -> dict:
    adjudication = json.loads((BENCH / "adjudication.json").read_text(encoding="utf-8"))
    items = barriers()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()

        def scan(page_path: str) -> dict:
            page = open_page(browser, f"{site_url}/{page_path}", offline=True)
            result = scan_page(page)
            page.context.close()
            return result

        control = scan("control/control.html")
        noise = {kind: _findings(control, kind) for kind in ("violations", "incomplete")}
        for item in items:
            result = scan(item["page"])
            item["found_rules"] = sorted({r for r, _ in _findings(result, "violations") - noise["violations"]})
            item["review_rules"] = sorted({r for r, _ in _findings(result, "incomplete") - noise["incomplete"]}
                                          - set(item["found_rules"]))
            item["status"] = classify(item, adjudication)
        chromium = browser.version
        browser.close()

    scored = [i for i in items if i["status"] != "excluded"]

    def rate(key: str, statuses: tuple[str, ...]) -> dict:
        hit = sum(i[key] in statuses for i in scored)
        return {"found": hit, "total": len(scored), "rate": round(hit / len(scored), 3)}

    categories = sorted({i["category"] for i in scored})
    return {
        "meta": {
            "date": date.today().isoformat(),
            "axe_version": control["axe_version"],
            "chromium": chromium,
            "git": subprocess.run(["git", "describe", "--always", "--dirty"], check=False,
                                  cwd=REPO, capture_output=True, text=True).stdout.strip(),
            "benchmark": "alphagov/accessibility-tool-audit @ e9e4611",
            "method": "found = a violation (not on the control page) from a rule adjudicated as "
                      "relevant to the barrier; see eval/govuk/adjudication.json",
        },
        "template_noise": {k: sorted(v) for k, v in noise.items()},
        "barriers_scored": len(scored),
        "barriers_excluded": len(items) - len(scored),
        "now": {"found": rate("status", ("found",)),
                "found_or_review": rate("status", ("found", "review"))},
        "axe_2018_same_barriers": {"found": rate("axe_2018", ("found",)),
                                   "found_or_review": rate("axe_2018", ("found", "review"))},
        "changes_since_2018": dict(Counter(f"{i['axe_2018']} -> {i['status']}" for i in scored
                                           if i["axe_2018"] != i["status"])),
        "by_category": {c: f"{sum(i['status'] == 'found' for i in scored if i['category'] == c)}"
                           f"/{sum(i['category'] == c for i in scored)}" for c in categories},
        "barriers": items,
    }


def main() -> None:
    with serve(BENCH) as site_url:
        result = evaluate(site_url)
    RESULTS.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")

    m = result["meta"]
    print(f"axe {m['axe_version']} | Chromium {m['chromium']} | git {m['git']}")
    print(f"Scored {result['barriers_scored']} barriers ({result['barriers_excluded']} excluded); "
          f"template noise removed: {result['template_noise']['violations']}\n")
    print(f"{'':28} {'found':>12} {'found+review':>14}")
    for label, key in (("axe now (CIF)", "now"), ("axe 2018 (GOV.UK study)", "axe_2018_same_barriers")):
        f, fr = result[key]["found"], result[key]["found_or_review"]
        print(f"{label:28} {f['found']:>4}/{f['total']} {f['rate']:>4.0%}"
              f"   {fr['found']:>4}/{fr['total']} {fr['rate']:>4.0%}")
    print(f"\nChanges since 2018: {result['changes_since_2018']}")
    print("By category (found/total):", ", ".join(f"{c} {v}" for c, v in result["by_category"].items()))
    print(f"Written to {RESULTS.relative_to(REPO)}")


if __name__ == "__main__":
    main()
