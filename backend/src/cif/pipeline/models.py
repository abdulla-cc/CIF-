"""Data models for audit results."""

from typing import Any, Literal

from pydantic import BaseModel

from cif.fix.patch import Patch
from cif.llm.prompts import RuleExplanation
from cif.score import Score


class NodeReport(BaseModel):
    target: list[str]
    html: str
    summary: str | None = None
    fix_explanation: str | None = None
    patch: Patch | None = None
    status: Literal[
        "verified",
        "still_failing",
        "introduced_new",
        "patch_not_applied",
        "rejected_unsafe",
        "not_verifiable",
        "unverified",
        "no_fix_proposed",
    ] = "no_fix_proposed"
    status_detail: str | None = None
    retried: bool = False


class RuleReport(BaseModel):
    rule: str
    group: Literal["wcag", "best-practice"]
    impact: str | None
    help: str
    help_url: str
    explanation: RuleExplanation | None = None
    nodes: list[NodeReport]


class ManualReviewItem(BaseModel):
    rule: str
    group: Literal["wcag", "best-practice"]
    impact: str | None
    help: str
    help_url: str
    nodes: list[dict[str, Any]]


class PageReport(BaseModel):
    url: str
    axe_version: str
    model: str | None = None  # the AI model that wrote the explanations and fixes, if any
    score: Score | None = None  # None only in reports saved before scores existed
    violations_before: int
    violations_after: int
    verified_fixes: int
    unstable_violations: list[Any] = []
    rules: list[RuleReport]
    needs_review: list[ManualReviewItem] = []
