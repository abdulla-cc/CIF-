import pytest

from cif.fix.baseline import baseline_fix
from cif.fix.patch import (
    Patch,
    RemoveAttribute,
    SetAttribute,
    SetStyle,
    SetText,
    SetTitle,
    check_safety,
)


@pytest.mark.parametrize(
    ("rule", "target", "html", "expected_cls"),
    [
        ("image-alt", ["#img"], "", SetAttribute),
        ("input-image-alt", ["#btn"], "", SetAttribute),
        ("link-name", ["a.btn"], "", SetAttribute),
        ("button-name", ["button"], "", SetAttribute),
        ("label", ["#inp"], "", SetAttribute),
        ("select-name", ["select"], "", SetAttribute),
        ("frame-title", ["iframe"], "", SetAttribute),
        ("html-has-lang", ["html"], "", SetAttribute),
        ("document-title", ["head"], "", SetTitle),
        ("aria-hidden-focus", ["#link"], "", RemoveAttribute),
        ("tabindex", ["#bad-tab"], "", RemoveAttribute),
        ("autocomplete-valid", ["#phone"], "", SetAttribute),
        ("color-contrast", ["#text"], "", SetStyle),
        ("empty-heading", ["h2"], "", SetText),
        ("aria-valid-attr-value", ["button"], '<button aria-expanded="yes">', SetAttribute),
    ],
)
def test_baseline_fix_produces_safe_patch(rule, target, html, expected_cls):
    patch = baseline_fix(rule, target, html)
    assert isinstance(patch, Patch)
    assert len(patch.operations) == 1
    assert isinstance(patch.operations[0], expected_cls)
    check_safety(patch)  # Must pass security checks


def test_baseline_fix_unknown_rule():
    assert baseline_fix("unknown-rule", ["#foo"]) is None
    assert baseline_fix("heading-order", ["h4"]) is None


def test_baseline_fix_empty_or_nested_target():
    assert baseline_fix("image-alt", []) is None
    assert baseline_fix("image-alt", ["iframe", "#img"]) is None
