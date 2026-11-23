"""Prompt templates and schemas for rule explanations and fix proposals."""

import json
from pathlib import Path

from pydantic import BaseModel

from cif.fix.patch import Patch

PROMPTS_DIR = Path(__file__).parent / "prompts"

EXPLANATION_TEMPLATE = (PROMPTS_DIR / "explanation_v1.txt").read_text(encoding="utf-8")
FIX_TEMPLATE = (PROMPTS_DIR / "fix_v1.txt").read_text(encoding="utf-8")
RETRY_FIX_TEMPLATE = (PROMPTS_DIR / "retry_fix_v1.txt").read_text(encoding="utf-8")


class RuleExplanation(BaseModel):
    summary: str
    why_it_matters: str


class ElementFix(BaseModel):
    target: list[str]
    explanation: str
    patch: Patch


class ProposedFixes(BaseModel):
    fixes: list[ElementFix]


def format_explanation_prompt(rule_id: str, group: str, impact: str, help_text: str, help_url: str) -> str:
    return EXPLANATION_TEMPLATE.format(
        rule_id=rule_id,
        group=group,
        impact=impact or "moderate",
        help_text=help_text,
        help_url=help_url,
    )


def format_fix_prompt(url: str, rule_id: str, help_text: str, nodes: list[dict]) -> str:
    nodes_parts = []
    for i, node in enumerate(nodes, 1):
        target = json.dumps(node.get("target", []))
        html = node.get("html", "")
        summary = node.get("summary", "")
        nodes_parts.append(
            f"Node {i}:\n"
            f"Target: {target}\n"
            f"Issue summary: {summary}\n"
            f"HTML:\n<untrusted_node_html>\n{html}\n</untrusted_node_html>\n"
        )
    return FIX_TEMPLATE.format(
        url=url,
        rule_id=rule_id,
        help_text=help_text,
        nodes_text="\n".join(nodes_parts),
    )


def format_retry_prompt(
    url: str,
    rule_id: str,
    help_text: str,
    target: list[str],
    html: str,
    previous_patch: Patch,
    status: str,
    detail: str,
) -> str:
    guidance = ""
    match status:
        case "still_failing":
            guidance = (
                "Guidance: The patch was applied, but axe-core still reported the violation. "
                "Ensure your patch correctly addresses all requirements of this rule."
            )
        case "introduced_new":
            guidance = (
                f"Guidance: The patch removed the original issue, but triggered new violations ({detail}). "
                "Ensure your fix is completely valid HTML and does not violate other accessibility rules."
            )
        case "patch_not_applied":
            guidance = (
                f"Guidance: The patch could not be applied ({detail}). "
                "Check that the selector matches the exact node and all patch operations are valid."
            )
        case "rejected_unsafe":
            guidance = (
                f"Guidance: The patch was rejected by the safety guardrail ({detail}). "
                "Do NOT remove or hide elements, and do not use forbidden tags or attributes."
            )

    return RETRY_FIX_TEMPLATE.format(
        url=url,
        rule_id=rule_id,
        help_text=help_text,
        target=json.dumps(target),
        html=html,
        previous_patch=json.dumps(previous_patch.model_dump(), indent=2),
        status=status,
        detail=detail or "none",
        guidance=guidance,
    )
