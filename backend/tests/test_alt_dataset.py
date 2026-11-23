import json
from pathlib import Path

from cif.eval.detection import REPO

DATASET_PATH = REPO / "eval" / "alt" / "dataset.json"


def test_alt_dataset_structure():
    assert DATASET_PATH.is_file()
    data = json.loads(DATASET_PATH.read_text(encoding="utf-8"))

    assert data["version"] == 1
    items = data["items"]
    assert len(items) == 80

    dev_items = [i for i in items if i["split"] == "dev"]
    test_items = [i for i in items if i["split"] == "test"]

    assert len(dev_items) == 20
    assert len(test_items) == 60

    valid_labels = {"good", "inadequate", "should_be_decorative"}

    for item in items:
        assert item["ground_truth"] in valid_labels
        assert (REPO / item["image_path"]).is_file()
        assert len(item["reason"]) > 0
        assert "alt" in item
        assert "context" in item
