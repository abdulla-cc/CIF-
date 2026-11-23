import json

from cif.fix.generator import explain_rule, propose_fixes_for_rule, propose_retry_fix
from cif.fix.patch import Patch, SetAttribute
from cif.llm.base import Client
from cif.llm.fake import FakeProvider


def test_explain_rule():
    reply = json.dumps({
        "summary": "Images must have alt attributes.",
        "why_it_matters": "Screen readers cannot describe images without alt text.",
    })
    client = Client(FakeProvider(reply))
    rule = {
        "rule": "image-alt",
        "group": "wcag",
        "impact": "critical",
        "help": "Images need alt",
        "help_url": "https://dequeuniversity.com",
    }
    exp = explain_rule(rule, client)
    assert exp.summary == "Images must have alt attributes."
    assert "Screen readers" in exp.why_it_matters


def test_propose_fixes_for_rule():
    reply = json.dumps({
        "fixes": [
            {
                "target": ["#logo"],
                "explanation": "Add alt='Company Logo'",
                "patch": {
                    "operations": [
                        {"op": "set_attribute", "selector": "#logo", "name": "alt", "value": "Company Logo"}
                    ]
                },
            }
        ]
    })
    client = Client(FakeProvider(reply))
    rule = {
        "rule": "image-alt",
        "help": "Images need alt",
        "nodes": [{"target": ["#logo"], "html": '<img id="logo">', "summary": "Missing alt"}],
    }
    fixes = propose_fixes_for_rule("http://example.com", rule, client)
    assert len(fixes) == 1
    assert fixes[0].target == ["#logo"]
    assert fixes[0].explanation == "Add alt='Company Logo'"
    assert isinstance(fixes[0].patch.operations[0], SetAttribute)


def test_propose_retry_fix():
    reply = json.dumps({
        "target": ["#btn"],
        "explanation": "Set aria-label on button",
        "patch": {
            "operations": [
                {"op": "set_attribute", "selector": "#btn", "name": "aria-label", "value": "Submit"}
            ]
        },
    })
    client = Client(FakeProvider(reply))
    prev_patch = Patch(operations=[SetAttribute(op="set_attribute", selector="#btn", name="title", value="x")])
    retry = propose_retry_fix(
        url="http://example.com",
        rule_id="button-name",
        help_text="Buttons need names",
        target=["#btn"],
        html="<button id='btn'></button>",
        previous_patch=prev_patch,
        status="still_failing",
        detail="violation still reported",
        client=client,
    )
    assert retry is not None
    assert retry.target == ["#btn"]
    assert retry.patch.operations[0].name == "aria-label"
