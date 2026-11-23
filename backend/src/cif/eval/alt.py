"""Evaluation harness for alt-text quality judging: baseline vs multimodal vision judge."""

import argparse
import json
import math
import subprocess
from datetime import date
from pathlib import Path

from cif.alt.baseline import baseline_judge_alt
from cif.alt.judge import judge_alt
from cif.eval.detection import REPO
from cif.llm.base import Cache, Client
from cif.llm.gemini import GeminiProvider

DATASET_PATH = REPO / "eval" / "alt" / "dataset.json"
RESULTS_DIR = REPO / "eval" / "results"
CACHE_DIR = REPO / "eval" / "cache"

CLASSES = ["good", "inadequate", "should_be_decorative"]

MIME_MAP = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
}


def wilson_interval(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """Calculate the 95% Wilson score confidence interval."""
    if total == 0:
        return (0.0, 0.0)
    p = successes / total
    denominator = 1 + z**2 / total
    center = (p + z**2 / (2 * total)) / denominator
    margin = (z * math.sqrt((p * (1 - p) / total) + (z**2 / (4 * total**2)))) / denominator
    return (round(max(0.0, center - margin), 3), round(min(1.0, center + margin), 3))


def compute_metrics(y_true: list[str], y_pred: list[str]) -> dict:
    total = len(y_true)
    matrix = {t: {p: 0 for p in CLASSES} for t in CLASSES}
    for t, p in zip(y_true, y_pred):
        if t in matrix and p in matrix[t]:
            matrix[t][p] += 1

    correct = sum(y_t == y_p for y_t, y_p in zip(y_true, y_pred))
    accuracy = round(correct / total, 3) if total else 0.0
    acc_ci = wilson_interval(correct, total)

    per_class = {}
    f1_sum = 0.0

    for c in CLASSES:
        tp = matrix[c][c]
        fp = sum(matrix[t][c] for t in CLASSES if t != c)
        fn = sum(matrix[c][p] for p in CLASSES if p != c)

        precision = round(tp / (tp + fp), 3) if (tp + fp) else 0.0
        recall = round(tp / (tp + fn), 3) if (tp + fn) else 0.0
        f1 = round(2 * precision * recall / (precision + recall), 3) if (precision + recall) else 0.0
        f1_sum += f1

        per_class[c] = {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        }

    macro_f1 = round(f1_sum / len(CLASSES), 3)

    return {
        "total": total,
        "correct": correct,
        "accuracy": accuracy,
        "accuracy_95ci": acc_ci,
        "macro_f1": macro_f1,
        "confusion_matrix": matrix,
        "per_class": per_class,
    }


def run_evaluation(split: str, model: str = "gemini-3.5-flash-lite", run: int = 0) -> dict:
    data = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    items = [i for i in data["items"] if i["split"] == split]
    if not items:
        raise ValueError(f"No items found for split '{split}'")

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache = Cache(CACHE_DIR / f"alt_judge_{split}.sqlite")
    provider = GeminiProvider(model, timeout=30)
    client = Client(provider, cache=cache)

    y_true = []
    baseline_preds = []
    vision_preds = []
    results = []

    for item in items:
        img_file = REPO / item["image_path"]
        img_bytes = img_file.read_bytes()
        mime = MIME_MAP.get(img_file.suffix.lower(), "image/jpeg")

        # 1. Baseline prediction
        b_verdict, b_reason = baseline_judge_alt(
            alt=item["alt"],
            src=item["image_path"],
            surrounding_text=item["context"],
        )

        # 2. Vision judge prediction
        v_judgment = judge_alt(
            image_bytes=img_bytes,
            mime_type=mime,
            alt=item["alt"],
            context=item["context"],
            client=client,
            run=run,
        )

        y_true.append(item["ground_truth"])
        baseline_preds.append(b_verdict)
        vision_preds.append(v_judgment.verdict)

        results.append({
            "id": item["id"],
            "image": item["image_path"],
            "alt": item["alt"],
            "context": item["context"],
            "ground_truth": item["ground_truth"],
            "baseline": {"verdict": b_verdict, "reason": b_reason},
            "vision": {
                "verdict": v_judgment.verdict,
                "reason": v_judgment.reason,
                "suggested_alt": v_judgment.suggested_alt,
            },
        })

    baseline_metrics = compute_metrics(y_true, baseline_preds)
    vision_metrics = compute_metrics(y_true, vision_preds)

    out = {
        "meta": {
            "date": date.today().isoformat(),
            "split": split,
            "model": model,
            "git": subprocess.run(
                ["git", "describe", "--always", "--dirty"],
                check=False,
                cwd=REPO,
                capture_output=True,
                text=True,
            ).stdout.strip(),
        },
        "baseline": baseline_metrics,
        "vision_judge": vision_metrics,
        "items": results,
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_file = RESULTS_DIR / f"alt_{split}.json"
    out_file.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8", newline="\n")
    return out


def print_report(out: dict) -> None:
    split = out["meta"]["split"]
    b = out["baseline"]
    v = out["vision_judge"]

    print(f"\nAlt-Text Judge Evaluation ({split.upper()} SPLIT - {b['total']} items)")
    print(f"Model: {out['meta']['model']} | Git: {out['meta']['git']}")
    print("=" * 65)
    print(f"{'Metric':20} {'Baseline':>18} {'Vision Judge':>20}")
    print("-" * 65)
    print(f"{'Accuracy':20} {b['accuracy']:>18.1%} {v['accuracy']:>20.1%}")
    print(f"{'95% CI':20} {str(b['accuracy_95ci']):>18} {str(v['accuracy_95ci']):>20}")
    print(f"{'Macro F1':20} {b['macro_f1']:>18.3f} {v['macro_f1']:>20.3f}")
    print("-" * 65)
    print("\nPer-Class Breakdown (Precision / Recall / F1):")
    for c in CLASSES:
        bp, br, bf = b["per_class"][c]["precision"], b["per_class"][c]["recall"], b["per_class"][c]["f1"]
        vp, vr, vf = v["per_class"][c]["precision"], v["per_class"][c]["recall"], v["per_class"][c]["f1"]
        print(f"  {c:22}: Baseline [{bp:.2f}/{br:.2f}/{bf:.2f}]  ->  Vision [{vp:.2f}/{vr:.2f}/{vf:.2f}]")

    print("\nConfusion Matrix (Vision Judge - rows=True, cols=Pred):")
    matrix = v["confusion_matrix"]
    print(f"{'':22} {'good':>8} {'inadequate':>12} {'decorative':>12}")
    for t in CLASSES:
        print(f"  {t:20} {matrix[t]['good']:>8} {matrix[t]['inadequate']:>12} {matrix[t]['should_be_decorative']:>12}")


def main():
    parser = argparse.ArgumentParser(description="Evaluate alt-text judge against keyword baseline.")
    parser.add_argument("--split", choices=["dev", "test"], required=True)
    parser.add_argument("--model", default="gemini-3.5-flash-lite")
    args = parser.parse_args()

    out = run_evaluation(args.split, model=args.model)
    print_report(out)


if __name__ == "__main__":
    main()
