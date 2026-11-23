"""Evaluate baseline vs single-shot LLM vs with-retry LLM fixes.

Usage:
    python -m cif.eval.llm_fixes --split dev
    python -m cif.eval.llm_fixes --split heldout
"""

import argparse
import json
import subprocess
from collections import Counter
from datetime import date

from playwright.sync_api import sync_playwright

from cif.eval.detection import REPO, SITE, serve
from cif.llm.base import Cache, Client
from cif.llm.gemini import GeminiProvider
from cif.pipeline.audit import audit_page

RESULTS_DIR = REPO / "eval" / "results"
CACHE_DIR = REPO / "eval" / "cache"


def run_evaluation(split: str, model: str = "gemini-3.5-flash-lite", run: int = 0) -> dict:
    truth = json.loads((SITE / "ground_truth.json").read_text(encoding="utf-8"))
    pages = [p for p, s in truth["pages"].items() if s == split]
    if not pages:
        raise ValueError(f"No pages found for split '{split}'")

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache = Cache(CACHE_DIR / f"fixes_{split}.sqlite")
    provider = GeminiProvider(model, timeout=30)
    client = Client(provider, cache=cache)

    baseline_results = []
    single_shot_results = []
    retry_results = []

    page_stats = {}

    with serve() as site_url, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        chromium_ver = browser.version

        for page in pages:
            url = f"{site_url}/{page}"
            print(f"Auditing {page}...")

            # 1. Baseline run
            b_report = audit_page(url, browser=browser, mode="baseline")
            # 2. Single-shot LLM run (no retry)
            s_report = audit_page(url, browser=browser, client=client, mode="llm", allow_retry=False)
            # 3. LLM with retry
            r_report = audit_page(url, browser=browser, client=client, mode="llm", allow_retry=True)

            page_stats[page] = {
                "violations_before": r_report.violations_before,
                "after_baseline": b_report.violations_after,
                "after_single_shot": s_report.violations_after,
                "after_with_retry": r_report.violations_after,
            }

            # Collect node-level results
            for b_rule, s_rule, r_rule in zip(b_report.rules, s_report.rules, r_report.rules):
                for b_node, s_node, r_node in zip(b_rule.nodes, s_rule.nodes, r_rule.nodes):
                    baseline_results.append({
                        "page": page,
                        "rule": b_rule.rule,
                        "target": b_node.target,
                        "status": b_node.status,
                        "detail": b_node.status_detail,
                    })
                    single_shot_results.append({
                        "page": page,
                        "rule": s_rule.rule,
                        "target": s_node.target,
                        "status": s_node.status,
                        "detail": s_node.status_detail,
                        "explanation": s_node.fix_explanation,
                        "patch": s_node.patch.model_dump() if s_node.patch else None,
                    })
                    retry_results.append({
                        "page": page,
                        "rule": r_rule.rule,
                        "target": r_node.target,
                        "status": r_node.status,
                        "detail": r_node.status_detail,
                        "explanation": r_node.fix_explanation,
                        "patch": r_node.patch.model_dump() if r_node.patch else None,
                        "retried": r_node.retried,
                    })

        browser.close()

    def summarize(items):
        counts = Counter(i["status"] for i in items)
        total = len(items)
        verified = counts["verified"]
        return {
            "total_items": total,
            "verified": verified,
            "verification_rate": round(verified / total, 3) if total else 0.0,
            "by_status": dict(counts),
        }

    # By rule summary
    rules = sorted({i["rule"] for i in retry_results})
    by_rule = {}
    for r in rules:
        b_hits = sum(i["status"] == "verified" for i in baseline_results if i["rule"] == r)
        s_hits = sum(i["status"] == "verified" for i in single_shot_results if i["rule"] == r)
        r_hits = sum(i["status"] == "verified" for i in retry_results if i["rule"] == r)
        tot = sum(i["rule"] == r for i in retry_results)
        by_rule[r] = {
            "total": tot,
            "baseline_verified": b_hits,
            "single_shot_verified": s_hits,
            "with_retry_verified": r_hits,
        }

    out = {
        "meta": {
            "date": date.today().isoformat(),
            "split": split,
            "model": model,
            "chromium": chromium_ver,
            "git": subprocess.run(
                ["git", "describe", "--always", "--dirty"],
                check=False,
                cwd=REPO,
                capture_output=True,
                text=True,
            ).stdout.strip(),
        },
        "summary": {
            "baseline": summarize(baseline_results),
            "single_shot": summarize(single_shot_results),
            "with_retry": summarize(retry_results),
        },
        "by_rule": by_rule,
        "pages": page_stats,
        "results": retry_results,
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_file = RESULTS_DIR / f"fixes_{split}.json"
    out_file.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8", newline="\n")
    return out


def main():
    parser = argparse.ArgumentParser(description="Evaluate fix verification rates.")
    parser.add_argument("--split", choices=["dev", "heldout"], required=True, help="Page split to evaluate")
    parser.add_argument("--model", default="gemini-3.5-flash-lite", help="LLM model name")
    args = parser.parse_args()

    result = run_evaluation(args.split, model=args.model)
    s = result["summary"]
    print(f"\nResults for split: {args.split}")
    print(f"Model: {result['meta']['model']} | Chromium: {result['meta']['chromium']}")
    print("-" * 55)
    print(f"{'Method':18} Verified / Total    Rate")
    print(f"{'Baseline (template)':18} {s['baseline']['verified']:>4} / {s['baseline']['total_items']:<4}  {s['baseline']['verification_rate']:.0%}")
    print(f"{'LLM Single-shot':18} {s['single_shot']['verified']:>4} / {s['single_shot']['total_items']:<4}  {s['single_shot']['verification_rate']:.0%}")
    print(f"{'LLM With Retry':18} {s['with_retry']['verified']:>4} / {s['with_retry']['total_items']:<4}  {s['with_retry']['verification_rate']:.0%}")
    print("-" * 55)
    print("\nBy Rule (Baseline -> Single-shot -> With-retry):")
    for r, stats in result["by_rule"].items():
        print(f"  {r:22} {stats['baseline_verified']}/{stats['total']} -> {stats['single_shot_verified']}/{stats['total']} -> {stats['with_retry_verified']}/{stats['total']}")


if __name__ == "__main__":
    main()
