
from cif.fix.patch import Patch, SetAttribute
from cif.llm.prompts import (
    ProposedFixes,
    RuleExplanation,
    format_explanation_prompt,
    format_fix_prompt,
    format_retry_prompt,
)


def test_rule_explanation_schema():
    data = {"summary": "Images need text.", "why_it_matters": "Screen readers need it."}
    exp = RuleExplanation.model_validate(data)
    assert exp.summary == "Images need text."


def test_proposed_fixes_schema():
    raw = {
        "fixes": [
            {
                "target": ["#logo"],
                "explanation": "Add alt attribute",
                "patch": {
                    "operations": [
                        {"op": "set_attribute", "selector": "#logo", "name": "alt", "value": "Logo"}
                    ]
                },
            }
        ]
    }
    pf = ProposedFixes.model_validate(raw)
    assert len(pf.fixes) == 1
    assert pf.fixes[0].target == ["#logo"]
    assert isinstance(pf.fixes[0].patch.operations[0], SetAttribute)


def test_format_explanation_prompt():
    prompt = format_explanation_prompt(
        rule_id="image-alt",
        group="wcag",
        impact="critical",
        help_text="Elements must have an alt attribute",
        help_url="https://example.com",
    )
    assert "image-alt" in prompt
    assert "critical" in prompt


def test_format_fix_prompt():
    prompt = format_fix_prompt(
        url="http://example.com",
        rule_id="image-alt",
        help_text="Images need alt",
        nodes=[{"target": ["#img1"], "html": '<img id="img1">', "summary": "Fix alt"}],
    )
    assert "http://example.com" in prompt
    assert "#img1" in prompt
    assert "<untrusted_node_html>" in prompt


def test_format_retry_prompt():
    prev = Patch(operations=[SetAttribute(op="set_attribute", selector="#btn", name="alt", value="x")])
    prompt = format_retry_prompt(
        url="http://example.com",
        rule_id="button-name",
        help_text="Buttons need text",
        target=["#btn"],
        html="<button id='btn'></button>",
        previous_patch=prev,
        status="still_failing",
        detail="violation still reported",
    )
    assert "still_failing" in prompt
    assert "button-name" in prompt
