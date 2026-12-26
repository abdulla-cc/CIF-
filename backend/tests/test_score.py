import pytest

from cif.score import score


def check(rule, impact, outcome):
    return {"rule": rule, "impact": impact, "outcome": outcome}


def test_hand_computed_example():
    result = score([
        check("image-alt", "critical", "failed"),       # 10 lost
        check("button-name", "critical", "passed"),     # 10 kept
        check("color-contrast", "serious", "passed"),   # 7 kept
        check("some-moderate", "moderate", "passed"),   # 3 kept
        check("some-minor", "minor", "failed"),         # 1 lost
    ])

    assert (result.passed_weight, result.failed_weight) == (20, 11)
    assert result.value == 64  # 20 / 31 = 64.5 %, rounded down


@pytest.mark.parametrize(("impact", "expected"),
                         [("critical", 50), ("serious", 58), ("moderate", 76), ("minor", 90)])
def test_worse_problems_cost_more(impact, expected):
    # 10/20, 10/17, 10/13, 10/11
    assert score([check("a", "critical", "passed"), check("b", impact, "failed")]).value == expected


def test_undecided_rules_do_not_move_the_score_but_are_listed():
    result = score([check("a", "serious", "passed"), check("b", "critical", "undecided")])

    assert result.value == 100
    assert [r.outcome for r in result.rules] == ["passed", "undecided"]


def test_one_small_failure_never_rounds_up_to_100():
    checks = [check(f"r{i}", "critical", "passed") for i in range(50)]

    assert score([*checks, check("x", "minor", "failed")]).value == 99


def test_all_failed_is_zero_and_nothing_decided_is_no_score():
    assert score([check("a", "minor", "failed")]).value == 0
    assert score([]).value is None
    assert score([check("a", "minor", "undecided")]).value is None
