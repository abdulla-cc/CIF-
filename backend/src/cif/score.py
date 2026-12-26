"""The page score: how much of what axe could decide on this page passed, weighted by severity.

    score = 100 x (weight of passed rules) / (weight of passed and failed rules), rounded down

- Only WCAG rules that apply to the page count. Best-practice advice does not.
- A rule fails if any element fails it, as in Lighthouse, whose 10/7/3 weights are used here too.
- Rules axe could not decide are left out of the sum and listed for a manual check.
- Rounded down, so 100 always means no counted rule failed.

It covers automated checks only. It is not a compliance score.
"""

from typing import Literal

from pydantic import BaseModel

WEIGHTS = {"critical": 10, "serious": 7, "moderate": 3, "minor": 1}


class ScoredRule(BaseModel):
    rule: str
    impact: Literal["critical", "serious", "moderate", "minor"]
    weight: int
    outcome: Literal["passed", "failed", "undecided"]


class Score(BaseModel):
    value: int | None  # None: axe could not decide any rule, which is not the same as 0 or 100
    passed_weight: int
    failed_weight: int
    rules: list[ScoredRule]  # everything needed to recompute the value by hand


def score(checks: list[dict]) -> Score:
    """Score the "checks" of a scan (see cif.scan.axe.scan_page)."""
    rules = [ScoredRule(weight=WEIGHTS[c["impact"]], **c) for c in checks]
    passed = sum(r.weight for r in rules if r.outcome == "passed")
    failed = sum(r.weight for r in rules if r.outcome == "failed")
    value = 100 * passed // (passed + failed) if passed + failed else None
    return Score(value=value, passed_weight=passed, failed_weight=failed, rules=rules)
