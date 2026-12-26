"""LLM explanation and fix generation with automated verification and retry."""

from pathlib import Path
from typing import Any

from cif.fix.patch import Patch
from cif.fix.verify import Fix, verify
from cif.llm.base import Client, LLMError, QuotaExhausted
from cif.llm.prompts import (
    ElementFix,
    ProposedFixes,
    RuleExplanation,
    format_explanation_prompt,
    format_fix_prompt,
    format_retry_prompt,
)


def explain_rule(rule: dict[str, Any], client: Client) -> RuleExplanation:
    """Generate a plain-English explanation for an axe rule.

    Cached by the client (same rule prompt gives the same explanation).
    """
    prompt = format_explanation_prompt(
        rule_id=rule["rule"],
        group=rule.get("group", "wcag"),
        impact=rule.get("impact") or "moderate",
        help_text=rule.get("help", ""),
        help_url=rule.get("help_url", ""),
    )
    explanation, _ = client.structured(prompt, RuleExplanation)
    return explanation


def propose_fixes_for_rule(
    url: str,
    rule: dict[str, Any],
    client: Client,
    max_nodes: int = 10,
) -> list[ElementFix]:
    """Propose fixes for violating nodes under a specific rule, batched in one LLM call."""
    nodes = rule.get("nodes", [])[:max_nodes]
    if not nodes:
        return []

    prompt = format_fix_prompt(
        url=url,
        rule_id=rule["rule"],
        help_text=rule.get("help", ""),
        nodes=nodes,
    )
    try:
        proposed, _ = client.structured(prompt, ProposedFixes)
        return proposed.fixes
    except QuotaExhausted:
        raise  # not "no fix found": the audit must say why it stopped
    except LLMError:
        # If the batch fails, return empty list rather than crashing the audit
        return []


def propose_retry_fix(
    url: str,
    rule_id: str,
    help_text: str,
    target: list[str],
    html: str,
    previous_patch: Patch,
    status: str,
    detail: str,
    client: Client,
) -> ElementFix | None:
    """Ask the LLM for one corrected patch after verification failed."""
    prompt = format_retry_prompt(
        url=url,
        rule_id=rule_id,
        help_text=help_text,
        target=target,
        html=html,
        previous_patch=previous_patch,
        status=status,
        detail=detail,
    )
    try:
        fix, _ = client.structured(prompt, ElementFix)
        return fix
    except QuotaExhausted:
        raise  # not "no fix found": the audit must say why it stopped
    except LLMError:
        return None


def verify_with_retry(
    browser,
    url: str,
    initial_fixes: list[ElementFix],
    rule_map: dict[str, dict[str, Any]],
    client: Client | None = None,
    recording: Path | None = None,
) -> dict[str, Any]:
    """Verify fixes on the page, with one retry attempt for failed fixes if client is provided.

    rule_map maps rule_id -> rule dict from axe scan.
    """
    # 1. First verification pass (single-shot)
    fixes_to_verify = [
        Fix(rule=f.target_rule if hasattr(f, "target_rule") else "", target=f.target, patch=f.patch)
        for f in initial_fixes
    ]
    # Keep track of rule name on Fix objects
    for f, orig in zip(fixes_to_verify, initial_fixes):
        # Infer rule if not set
        if not f.rule:
            for rule_id, rdata in rule_map.items():
                for node in rdata.get("nodes", []):
                    if node.get("target") == f.target:
                        f.rule = rule_id
                        break
                if f.rule:
                    break

    first_run = verify(browser, url, fixes_to_verify, recording=recording)
    results = first_run["results"]

    # Annotate results with original explanation and attempts
    for r, orig in zip(results, initial_fixes):
        r["explanation"] = orig.explanation
        r["patch"] = orig.patch
        r["retried"] = False
        r["single_shot_status"] = r["status"]

    # 2. If client is provided, attempt retry for non-verified fixes
    if client:
        retry_candidates = []
        for i, r in enumerate(results):
            if r["status"] in {"still_failing", "introduced_new", "patch_not_applied", "rejected_unsafe"}:
                rule_info = rule_map.get(r["rule"], {})
                # Find matching node HTML
                node_html = ""
                for n in rule_info.get("nodes", []):
                    if n.get("target") == r["target"]:
                        node_html = n.get("html", "")
                        break

                retry_candidates.append((i, r, rule_info, node_html))

        if retry_candidates:
            retry_fixes_to_verify = []
            retry_indices = []
            for i, r, rule_info, node_html in retry_candidates:
                retry_elem_fix = propose_retry_fix(
                    url=url,
                    rule_id=r["rule"],
                    help_text=rule_info.get("help", ""),
                    target=r["target"],
                    html=node_html,
                    previous_patch=r["patch"],
                    status=r["status"],
                    detail=r.get("detail", ""),
                    client=client,
                )
                if retry_elem_fix:
                    retry_fixes_to_verify.append(
                        Fix(rule=r["rule"], target=r["target"], patch=retry_elem_fix.patch)
                    )
                    retry_indices.append((i, retry_elem_fix))

            if retry_fixes_to_verify:
                second_run = verify(browser, url, retry_fixes_to_verify, recording=recording)
                for (orig_idx, new_fix), new_res in zip(retry_indices, second_run["results"]):
                    if new_res["status"] == "verified":
                        results[orig_idx]["status"] = "verified"
                        results[orig_idx]["detail"] = None
                        results[orig_idx]["patch"] = new_fix.patch
                        results[orig_idx]["explanation"] = new_fix.explanation
                        results[orig_idx]["retried"] = True
                    else:
                        results[orig_idx]["detail"] = f"Retry failed: {new_res.get('detail')}"
                        results[orig_idx]["retried"] = True

    # Recalculate verified count
    verified_patches = [r["patch"] for r in results if r["status"] == "verified"]
    # Re-verify all verified together to get combined remaining violations
    if verified_patches:
        from cif.fix.verify import Fix as FinalFix
        all_verified_fixes = [FinalFix(rule=r["rule"], target=r["target"], patch=r["patch"])
                              for r in results if r["status"] == "verified"]
        final_check = verify(browser, url, all_verified_fixes, recording=recording)
        after_count = final_check["violations_after_all_verified_fixes"]
    else:
        after_count = first_run["violations_before"]

    return {
        "url": url,
        "violations_before": first_run["violations_before"],
        "violations_after_all_verified_fixes": after_count,
        "unstable": first_run["unstable"],
        "results": results,
    }
