"""Offline calibration. Run python -m services.final_ats.calibrate reviews.csv report.json."""
import argparse
import csv
import itertools
import json
from pathlib import Path

import numpy as np

from . import v31
from .service import extract_text_from_bytes
from .standalone.config import CONFIG
from .review import fingerprint, REVIEW_REVISION

COMPONENTS = ("skill_match", "semantic_similarity", "experience_match", "education_match")


def load_pairs(path):
    splits = {"calibration": [], "validation": []}
    resume_splits, jd_splits, seen = {}, {}, set()
    with path.open(encoding="utf-8-sig", newline="") as file:
        for n, row in enumerate(csv.DictReader(file), 2):
            split = row["split"]
            if split not in splits:
                raise ValueError(f"Row {n}: invalid split")
            try:
                label = float(row["recruiter_score"])
            except (ValueError, TypeError, KeyError) as exc:
                raise ValueError(f"Row {n}: independent recruiter rating required") from exc
            if not np.isfinite(label) or not 0 <= label <= 100:
                raise ValueError(f"Row {n}: rating must be 0–100")
            if row.get("components_json"):
                if row.get("revision") != REVIEW_REVISION:
                    raise ValueError(f"Row {n}: incompatible scoring revision")
                resume_hash, jd_hash = row["resume_hash"], row["jd_hash"]
                if any(len(value) != 64 or any(c not in "0123456789abcdef" for c in value)
                       for value in (resume_hash, jd_hash)):
                    raise ValueError(f"Row {n}: invalid document fingerprint")
                components = json.loads(row["components_json"])
                values = [float(components[key]) for key in COMPONENTS]
                if any(not np.isfinite(value) or not 0 <= value <= 100 for value in values):
                    raise ValueError(f"Row {n}: invalid score component")
            else:
                resume_path = path.parent / row["resume_path"]
                text = extract_text_from_bytes(resume_path.read_bytes(), resume_path.name)
                jd = row["jd_text"].strip()
                resume_hash, jd_hash = fingerprint(text), fingerprint(jd)
                result = v31.score(text, jd)
                values = [result["components"][key] for key in COMPONENTS]
            if (resume_hash, jd_hash) in seen:
                raise ValueError(f"Row {n}: duplicate pair")
            seen.add((resume_hash, jd_hash))
            for mapping, key in ((resume_splits, resume_hash), (jd_splits, jd_hash)):
                if mapping.setdefault(key, split) != split:
                    raise ValueError(f"Row {n}: resume or JD overlaps between splits")
            splits[split].append((values, label, jd_hash))
    return splits


def evaluate(rows, weights):
    predicted = np.array([row[0] for row in rows]) @ weights
    labels = np.array([row[1] for row in rows])
    error = predicted - labels
    comparisons = agreements = 0
    for i, first in enumerate(rows):
        for j in range(i + 1, len(rows)):
            if first[2] != rows[j][2] or labels[i] == labels[j]:
                continue
            comparisons += 1
            agreements += bool((predicted[i] - predicted[j]) * (labels[i] - labels[j]) > 0)
    return dict(pairs=len(rows), mean_absolute_error=round(float(np.abs(error).mean()), 2),
                within_10_points_pct=round(float((np.abs(error) <= 10).mean() * 100), 2),
                mean_signed_error=round(float(error.mean()), 2),
                ranking_agreement_pct=round(100 * agreements / comparisons, 2) if comparisons else None,
                ranking_comparisons=comparisons)


def fit(splits):
    train, validation = splits["calibration"], splits["validation"]
    if len(train) < 10 or len(validation) < 5:
        raise ValueError("Provide at least 10 calibration and 5 validation ratings.")
    base = np.array([getattr(CONFIG.weights, k) for k in COMPONENTS])
    features = np.array([row[0] for row in train])
    labels = np.array([row[1] for row in train])
    candidates = [base]
    for values in itertools.product(range(30, 56, 5), range(20, 41, 5),
                                     range(10, 31, 5), range(5, 16, 5)):
        if sum(values) == 100:
            candidates.append(np.array(values) / 100)
    def loss(weights):
        return float(np.abs(features @ weights - labels).mean() + 2 * np.abs(weights-base).sum())
    best = min(candidates, key=loss)
    # Validation is reported after selection. It never participates in fitting.
    return {
        "baseline_weights": dict(zip(COMPONENTS, base.tolist())),
        "proposed_weights": dict(zip(COMPONENTS, best.tolist())),
        "calibration_before": evaluate(train, base),
        "calibration_after": evaluate(train, best),
        "validation_before": evaluate(validation, base),
        "validation_after": evaluate(validation, best),
        "activated": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reviews", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    result = fit(load_pairs(args.reviews))
    args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
