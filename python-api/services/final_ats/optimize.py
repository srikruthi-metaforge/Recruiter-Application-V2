"""Operator command for applying a validated ATS optimization package.

Execute from python-api:
    python -m services.final_ats.optimize check package.json
    python -m services.final_ats.optimize activate package.json
    python -m services.final_ats.optimize rollback

This command recomputes results and only updates the V3.1 profile. The
standalone and legacy V3 scoring formulas are unaffected.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import tempfile

import numpy as np

from .calibrate import COMPONENTS, evaluate, fit
from .review import REVIEW_REVISION
from .standalone.config import CONFIG
from .weight_profile import PROFILE_PATH, active_weights, validate_weights


def decode_rows(rows):
    if not isinstance(rows, list):
        raise ValueError("Review rows are required")
    splits = {"calibration": [], "validation": []}
    seen, resume_splits, jd_splits = set(), {}, {}
    for row in rows:
        split = row["split"]
        if split not in splits or row["revision"] != REVIEW_REVISION:
            raise ValueError("Invalid review split or scoring revision")
        resume_hash, jd_hash = row["resume_hash"], row["jd_hash"]
        if not all(re.fullmatch(r"[0-9a-f]{64}", key) for key in (resume_hash, jd_hash)):
            raise ValueError("Invalid document fingerprints")
        if (resume_hash, jd_hash) in seen:
            raise ValueError("Duplicate review pair")
        seen.add((resume_hash, jd_hash))
        for mapping, key in ((resume_splits, resume_hash), (jd_splits, jd_hash)):
            if mapping.setdefault(key, split) != split:
                raise ValueError("Document appears in both review groups")
        label, ats = float(row["recruiter_score"]), float(row["ats_score"])
        data = json.loads(row["components_json"])
        values = [float(data[key]) for key in COMPONENTS]
        if any(not np.isfinite(value) or not 0 <= value <= 100 for value in [label, ats, *values]):
            raise ValueError("Invalid review score")
        baseline = sum(getattr(CONFIG.weights, key) * value for key, value in zip(COMPONENTS, values))
        if abs(baseline - ats) > 0.02:
            raise ValueError("Review score differs from the current baseline")
        splits[split].append((values, label, jd_hash))
    return splits, set(resume_splits), set(jd_splits)


def verify_package(package):
    if package.get("schema") != "ats-optimization-package-v1":
        raise ValueError("Invalid optimization package")
    calibration, used_resumes, used_jds = decode_rows(package["calibrationReviews"])
    fresh, fresh_resumes, fresh_jds = decode_rows(package["unseenReviews"])
    if used_resumes & fresh_resumes or used_jds & fresh_jds:
        raise ValueError("Unseen test contains documents used for calibration or pilot validation")
    if fresh["calibration"] or len(fresh["validation"]) < 10:
        raise ValueError("At least ten unseen validation pairs are required")
    result = fit(calibration)
    proposed = result["proposed_weights"]
    expected = package["proposedWeights"]
    if any(abs(proposed[key] - float(value) / 100) > 0.00001
           for key, value in zip(COMPONENTS, expected)) or len(expected) != len(COMPONENTS):
        raise ValueError("Proposed weights do not match independent recomputation")
    weights = validate_weights(proposed)
    before = evaluate(fresh["validation"], np.array(list(result["baseline_weights"].values())))
    after = evaluate(fresh["validation"], np.array(list(proposed.values())))
    passed = (after["within_10_points_pct"] >= 85
              and after["mean_absolute_error"] <= before["mean_absolute_error"]
              and after["ranking_agreement_pct"] is not None
              and after["ranking_agreement_pct"] >= 90
              and after["ranking_agreement_pct"] >= before["ranking_agreement_pct"])
    return {"weights": asdict(weights), "before": before, "after": after, "passed": passed}


def write_profile(result, path=PROFILE_PATH):
    if not result["passed"]:
        raise ValueError("The unseen validation targets were not met")
    validate_weights(result["weights"])
    if path.exists():
        raise ValueError("An active calibrated profile already exists. Roll back before replacing it.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf8", delete=False) as file:
        json.dump(result, file, indent=2)
        temporary = Path(file.name)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def rollback(path=PROFILE_PATH):
    if path.exists():
        # Rename to preserve an audit copy and allow the baseline to resume.
        from datetime import datetime, timezone
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path.rename(path.with_name(f"rolled_back_v31_weights_{stamp}.json"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "activate", "rollback", "status"])
    parser.add_argument("package", type=Path, nargs="?")
    args = parser.parse_args()
    if args.action == "rollback":
        rollback()
        print("Baseline restored")
    elif args.action == "status":
        print(json.dumps(asdict(active_weights()), indent=2))
    else:
        if not args.package:
            parser.error("Provide an optimization package")
        result = verify_package(json.loads(args.package.read_text(encoding="utf-8-sig")))
        if args.action == "activate":
            write_profile(result)
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
