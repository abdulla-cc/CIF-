"""Verify a file of fixes against the seeded test site.

Usage: python -m cif.eval.fixes eval/fixes/handwritten_dev.json
       (writes eval/results/verification_<file name>.json)
"""

import json
import subprocess
import sys
from collections import Counter
from datetime import date
from pathlib import Path

from playwright.sync_api import sync_playwright

from cif.eval.detection import REPO, serve
from cif.fix.verify import Fix, verify


def evaluate(site_url: str, entries: list[dict]) -> dict:
    pages = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for page in dict.fromkeys(e["page"] for e in entries):  # keeps file order
            batch = [e for e in entries if e["page"] == page]
            fixes = [Fix(rule=e["rule"], target=e["target"], patch=e["patch"]) for e in batch]
            result = verify(browser, f"{site_url}/{page}", fixes)
            for entry, outcome in zip(batch, result["results"]):
                outcome["bug"] = entry.get("bug")
            pages[page] = result
        chromium = browser.version
        browser.close()

    results = [r for p in pages.values() for r in p["results"]]
    counts = Counter(r["status"] for r in results)
    return {
        "meta": {
            "date": date.today().isoformat(),
            "chromium": chromium,
            "git": subprocess.run(["git", "describe", "--always", "--dirty"], check=False,
                                  cwd=REPO, capture_output=True, text=True).stdout.strip(),
        },
        "fixes": len(results),
        "verified": counts["verified"],
        "verification_rate": round(counts["verified"] / len(results), 3),
        "by_status": dict(counts),
        "pages": {p: {"violations_before": r["violations_before"],
                      "violations_after_all_verified_fixes": r["violations_after_all_verified_fixes"]}
                  for p, r in pages.items()},
        "results": [{k: r.get(k) for k in ("bug", "rule", "target", "status", "detail")}
                    for r in results],
    }


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    source = Path(sys.argv[1])
    entries = json.loads(source.read_text(encoding="utf-8"))["fixes"]
    with serve() as site_url:
        result = evaluate(site_url, entries)
    result["meta"]["fixes_file"] = source.as_posix()
    out = REPO / "eval" / "results" / f"verification_{source.stem}.json"
    out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")

    print(f"Chromium {result['meta']['chromium']} | git {result['meta']['git']}\n")
    for r in result["results"]:
        print(f"  {r['bug'] or '':4} {r['rule']:20} {r['status']:18} {r.get('detail') or ''}")
    print(f"\nVerified {result['verified']}/{result['fixes']} ({result['verification_rate']:.0%}); "
          f"by status: {result['by_status']}")
    for page, p in result["pages"].items():
        print(f"  {page:16} violations {p['violations_before']} -> "
              f"{p['violations_after_all_verified_fixes']} with all verified fixes applied")
    print(f"Written to {out.relative_to(REPO)}")


if __name__ == "__main__":
    main()
