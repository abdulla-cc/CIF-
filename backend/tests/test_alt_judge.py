import json
import pytest

from cif.alt.judge import AltJudgment, format_judge_prompt, judge_alt
from cif.llm.base import Client
from cif.llm.fake import FakeProvider


def test_format_judge_prompt():
    prompt = format_judge_prompt(alt="A red car", context="Car catalog page")
    assert "A red car" in prompt
    assert "Car catalog page" in prompt


def test_judge_alt_with_fake_provider():
    reply = json.dumps({
        "verdict": "good",
        "reason": "The alt text accurately describes the image.",
        "suggested_alt": None,
    })
    client = Client(FakeProvider(reply))
    img_data = b"fake-png-bytes"
    res = judge_alt(img_data, "image/png", "A red car", client=client)
    assert res.verdict == "good"
    assert "accurately describes" in res.reason


def test_judge_alt_image_too_large():
    client = Client(FakeProvider("{}"))
    large_data = b"x" * (2 * 1024 * 1024 + 1)
    with pytest.raises(ValueError, match="exceeds maximum limit"):
        judge_alt(large_data, "image/png", "alt", client=client)
