"""Validated V3.1 weights, isolated from the standalone fallback."""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
import logging
from pathlib import Path

from .standalone.config import CONFIG, ScoringWeights

PROFILE_PATH = Path(__file__).parent / "data" / "active_v31_weights.json"
COMPONENTS = ("skill_match", "semantic_similarity", "experience_match", "education_match")
log = logging.getLogger(__name__)


def validate_weights(weights):
    if set(weights) != set(COMPONENTS):
        raise ValueError("Invalid scoring components")
    limits = {"skill_match": (0.30, 0.55), "semantic_similarity": (0.20, 0.40),
              "experience_match": (0.10, 0.30), "education_match": (0.05, 0.15)}
    for key, value in weights.items():
        if type(value) not in (int, float) or not limits[key][0] <= value <= limits[key][1]:
            raise ValueError("Invalid scoring weight")
    result = ScoringWeights(**weights)
    result.validate()
    return result


def active_weights():
    if PROFILE_PATH.is_file():
        try:
            data = json.loads(PROFILE_PATH.read_text(encoding="utf8"))
            return validate_weights(data["weights"])
        except (OSError, ValueError, TypeError, KeyError):
            log.exception("Invalid V3.1 weight profile; using configured baseline")
    return CONFIG.weights


def weight_revision(weights):
    if weights == CONFIG.weights:
        return "v3.1-evidence-20261230"
    digest = hashlib.sha256(json.dumps(asdict(weights), sort_keys=True).encode()).hexdigest()[:12]
    return "v3.1-calibrated-" + digest
