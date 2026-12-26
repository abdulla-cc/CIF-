"""Audit a website you are allowed to audit: python -m cif.pipeline https://example.com/"""

import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

from cif.pipeline.audit import audit_site


def main() -> None:
    parser = argparse.ArgumentParser(description="Crawl a site and audit each page.")
    parser.add_argument("url")
    parser.add_argument("--under", default="", metavar="FOLDER",
                        help="stay inside this folder, e.g. docs/ (no leading slash: Git Bash "
                             "would turn /docs/ into a Windows path)")
    parser.add_argument("--max-pages", type=int, default=10)
    parser.add_argument("--max-depth", type=int, default=2)
    parser.add_argument("--delay", type=float, default=1.0, help="seconds between pages")
    parser.add_argument("--fix", action="store_true", help="also try the rule-based fixes (no AI)")
    parser.add_argument("--out", type=Path, help="write the full report as JSON")
    args = parser.parse_args()

    pages = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for visit, report in audit_site(
                browser, args.url, mode="baseline" if args.fix else "scan_only", under="/" + args.under.lstrip("/"),
                max_pages=args.max_pages, max_depth=args.max_depth, delay=max(1.0, args.delay)):
            line = f"{visit.status:15} {visit.url}"
            if report:
                value = report.score.value
                line += f"\n    score {'not available' if value is None else f'{value}/100'}"
                rules = ", ".join(f"{r.rule} x{len(r.nodes)}" for r in report.rules)
                line += f"\n    {report.violations_before} problems: {rules or 'none found automatically'}"
                line += f"\n    {len(report.needs_review)} rules need a manual check"
                if args.fix:
                    line += (f"\n    {report.verified_fixes} fixes verified; "
                             f"{report.violations_after} problems left with them applied")
            elif visit.detail:
                line += f"  ({visit.detail})"
            print(line, flush=True)
            pages.append({"url": visit.url, "depth": visit.depth, "status": visit.status,
                          "detail": visit.detail,
                          "report": report.model_dump(mode="json") if report else None})
        browser.close()
    print("Automated checks find only some accessibility problems. The score covers automated checks only and is not a compliance score.")
    if args.out:
        args.out.write_text(json.dumps(pages, indent=2, ensure_ascii=False) + "\n",
                            encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
