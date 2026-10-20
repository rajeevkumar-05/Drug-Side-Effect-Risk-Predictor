"""Optional offline experiment using reviewed, structured labels.

Input JSONL: {"text": "...", "ingredient_group": "...", "side_effects": ["nausea", ...]}
Run: python experiments/train_model.py reviewed.jsonl --output artifacts/experiment
The original CSV is intentionally unsupported: it has no reliable effect delimiters.
"""
from collections import Counter
from pathlib import Path
import argparse
import json
import platform
import time


def read_rows(path):
    rows = []
    with Path(path).open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row.get("text"), str) or not row["text"].strip():
                raise ValueError(f"Line {number}: nonempty text is required.")
            if not isinstance(row.get("ingredient_group"), str) or not row["ingredient_group"].strip():
                raise ValueError(f"Line {number}: ingredient_group is required to prevent group leakage.")
            labels = row.get("side_effects")
            if not isinstance(labels, list) or not labels or not all(isinstance(x, str) and x.strip() for x in labels):
                raise ValueError(f"Line {number}: side_effects must be a reviewed list of individual labels, not a string.")
            row["side_effects"] = sorted(set(x.strip().casefold() for x in labels))
            row["ingredient_group"] = row["ingredient_group"].strip().casefold()
            rows.append(row)
    if len(rows) < 20 or len({r["ingredient_group"] for r in rows}) < 5:
        raise ValueError("At least 20 reviewed examples across five ingredient groups are required.")
    # Exact feature duplicates assigned to different groups defeat grouped evaluation.
    seen = {}
    for row in rows:
        key = " ".join(row["text"].casefold().split())
        if key in seen and seen[key] != row["ingredient_group"]:
            raise ValueError("Identical text occurs in different ingredient groups. Correct the group identities first.")
        seen[key] = row["ingredient_group"]
    return rows


def train(input_path, output, min_positive=5):
    import joblib
    import numpy as np
    import sklearn
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import f1_score, precision_score, recall_score
    from sklearn.model_selection import GroupShuffleSplit
    from sklearn.multiclass import OneVsRestClassifier
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import MultiLabelBinarizer

    started = time.perf_counter()
    rows = read_rows(input_path)
    groups = [row["ingredient_group"] for row in rows]
    train_idx, test_idx = next(GroupShuffleSplit(n_splits=1, test_size=.2, random_state=42).split(rows, groups=groups))
    training = [rows[i] for i in train_idx]
    testing = [rows[i] for i in test_idx]
    counts = Counter(label for row in training for label in row["side_effects"])
    labels = sorted(label for label, count in counts.items() if min_positive <= count < len(training))
    if not labels:
        raise ValueError("No labels have enough positive and negative training examples. Add reviewed data.")
    encoder = MultiLabelBinarizer(classes=labels)
    encoder.fit([labels])
    label_set = set(labels)
    y_train = encoder.transform([[x for x in r["side_effects"] if x in label_set] for r in training])
    y_test = encoder.transform([[x for x in r["side_effects"] if x in label_set] for r in testing])
    pipeline = Pipeline([
        ("tfidf", TfidfVectorizer(max_features=12000, ngram_range=(1, 2), sublinear_tf=True)),
        ("classifier", OneVsRestClassifier(LogisticRegression(max_iter=1000, class_weight="balanced", random_state=42))),
    ])
    pipeline.fit([r["text"] for r in training], y_train)
    texts = [r["text"] for r in testing]
    inference_started = time.perf_counter()
    prediction = pipeline.predict(texts)
    if prediction.ndim == 1:
        prediction = prediction.reshape(-1, 1)
    inference_seconds = time.perf_counter() - inference_started
    baseline = np.tile((y_train.mean(axis=0) >= .5).astype(int), (len(testing), 1))
    excluded = sorted({x for r in rows for x in r["side_effects"]} - label_set)
    test_label_count = sum(len(r["side_effects"]) for r in testing)
    included_test_count = sum(x in label_set for r in testing for x in r["side_effects"])
    metrics = {
        "purpose": "Experimental label suggestion, not patient risk prediction. Evaluation covers retained labels only.",
        "train_rows": len(training), "test_rows": len(testing), "train_groups": len({groups[i] for i in train_idx}),
        "test_groups": len({groups[i] for i in test_idx}),
        "group_overlap": len({groups[i] for i in train_idx} & {groups[i] for i in test_idx}),
        "micro_f1": float(f1_score(y_test, prediction, average="micro", zero_division=0)),
        "macro_f1": float(f1_score(y_test, prediction, average="macro", zero_division=0)),
        "micro_precision": float(precision_score(y_test, prediction, average="micro", zero_division=0)),
        "micro_recall": float(recall_score(y_test, prediction, average="micro", zero_division=0)),
        "baseline_micro_f1": float(f1_score(y_test, baseline, average="micro", zero_division=0)),
        "test_label_occurrence_coverage": included_test_count / max(test_label_count, 1),
        "empty_prediction_fraction": float(np.mean(prediction.sum(axis=1) == 0)),
        "excluded_labels": excluded, "retained_labels": labels, "minimum_train_positives": min_positive,
        "per_label": {label: {"test_support": int(y_test[:, i].sum()),
                              "precision": float(precision_score(y_test[:, i], prediction[:, i], zero_division=0)),
                              "recall": float(recall_score(y_test[:, i], prediction[:, i], zero_division=0)),
                              "f1": float(f1_score(y_test[:, i], prediction[:, i], zero_division=0))}
                      for i, label in enumerate(labels)},
        "test_batch_inference_seconds": inference_seconds,
        "python": platform.python_version(), "scikit_learn": sklearn.__version__,
        "input_sha256": __import__("hashlib").sha256(Path(input_path).read_bytes()).hexdigest(),
        "split": {"random_seed": 42, "method": "GroupShuffleSplit", "test_fraction": .2,
                  "train_indices": train_idx.tolist(), "test_indices": test_idx.tolist()},
    }
    destination = Path(output)
    destination.mkdir(parents=True, exist_ok=True)
    artifact = destination / "model.joblib"
    joblib.dump({"pipeline": pipeline, "encoder": encoder, "metadata": metrics}, artifact, compress=3)
    metrics["artifact_bytes"] = artifact.stat().st_size
    metrics["elapsed_seconds"] = time.perf_counter() - started
    (destination / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", default="artifacts/experiment")
    parser.add_argument("--min-positive", type=int, default=5)
    args = parser.parse_args()
    if args.min_positive < 1:
        parser.error("--min-positive must be positive")
    try:
        print(json.dumps(train(args.input, args.output, args.min_positive), indent=2))
    except (ValueError, OSError) as error:
        parser.exit(1, f"Training stopped: {error}\n")
