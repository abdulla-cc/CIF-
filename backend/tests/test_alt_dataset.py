import hashlib
import json

from cif.eval.detection import REPO

DATASET_PATH = REPO / "eval" / "alt" / "dataset.json"


def test_alt_dataset_structure():
    assert DATASET_PATH.is_file()
    data = json.loads(DATASET_PATH.read_text(encoding="utf-8"))

    assert data["version"] == 2
    items = data["items"]
    assert len(items) == 68

    dev_items = [i for i in items if i["split"] == "dev"]
    test_items = [i for i in items if i["split"] == "test"]

    assert len(dev_items) == 20
    assert len(test_items) == 48

    valid_labels = {"good", "inadequate", "should_be_decorative"}

    for item in items:
        assert item["ground_truth"] in valid_labels
        assert (REPO / item["image_path"]).is_file()
        assert "alt" in item
        assert "context" in item


def test_new_test_images_are_unique_and_never_in_dev():
    folder = DATASET_PATH.parent
    pairs = json.loads((folder / "to_label.json").read_text(encoding="utf-8"))
    sources = json.loads((folder / "test_image_sources.json").read_text(encoding="utf-8"))
    dev = [i for i in json.loads(DATASET_PATH.read_text(encoding="utf-8"))["items"] if i["split"] == "dev"]

    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    new = [digest(folder / p["image"]) for p in pairs]
    assert len(set(new)) == len(pairs) == 48  # one pair per image, so items are independent
    assert not set(new) & {digest(REPO / i["image_path"]) for i in dev}  # no dev/test leakage
    assert {p["id"] for p in pairs} == {s["id"] for s in sources}  # every image has a licence record
    assert not any("label" in key or "truth" in key for p in pairs for key in p)  # labelling is blind


def test_test_split_matches_the_blind_labels():
    folder = DATASET_PATH.parent
    labels = json.loads((folder / "labels_pass1.json").read_text(encoding="utf-8"))
    test = [i for i in json.loads(DATASET_PATH.read_text(encoding="utf-8"))["items"] if i["split"] == "test"]
    assert {i["id"]: i["ground_truth"] for i in test} == {k: v["label"] for k, v in labels.items()}
