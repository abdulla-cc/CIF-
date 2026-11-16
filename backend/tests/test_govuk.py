import pytest

from cif.eval.govuk import barriers, classify

ADJ = {
    "excluded": {"tests/elsewhere.html": "barrier is on a linked page"},
    "verdicts": {
        "tests/relevant.html": {"rules_fired": ["label", "heading-order"], "relevant_rules": ["label"]},
        "tests/incidental.html": {"rules_fired": ["heading-order"], "relevant_rules": []},
        "tests/review.html": {"rules_fired": ["video-caption"], "relevant_rules": ["video-caption"]},
    },
}


def item(page, found=(), review=()):
    return {"page": page, "found_rules": list(found), "review_rules": list(review)}


def test_classification_rules():
    assert classify(item("tests/elsewhere.html", found=["x"]), ADJ) == "excluded"
    assert classify(item("tests/nothing.html"), ADJ) == "missed"
    assert classify(item("tests/relevant.html", found=["label", "heading-order"]), ADJ) == "found"
    assert classify(item("tests/incidental.html", found=["heading-order"]), ADJ) == "missed"
    assert classify(item("tests/review.html", review=["video-caption"]), ADJ) == "review"


def test_new_findings_must_be_adjudicated_first():
    with pytest.raises(ValueError, match="Unadjudicated"):
        classify(item("tests/unknown.html", found=["image-alt"]), ADJ)
    with pytest.raises(ValueError, match="Unadjudicated"):  # same page, but axe now fires another rule
        classify(item("tests/relevant.html", found=["label", "target-size"]), ADJ)


def test_every_benchmark_page_maps_to_tests_json():
    items = barriers()
    assert len(items) == 142
    assert len({(i["category"], i["name"]) for i in items}) == 142
