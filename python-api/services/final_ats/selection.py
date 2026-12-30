"""Select the portal score independently of legacy diagnostic fields."""
import logging
import math
import os

log = logging.getLogger(__name__)


def configured_engine():
    return os.getenv("ATS_ENGINE", "v4").strip().lower()


def portal_score(resume, jd, backup):
    engine = configured_engine()
    if engine in ("v3", "v3.1", "v4"):
        try:
            if engine == "v4":
                from .v4 import score
            elif engine == "v3.1":
                from .v31 import score
            else:
                from .v3 import score
            result = score(resume, jd)
            if not math.isfinite(result["score"]) or not 0 <= result["score"] <= 100:
                raise ValueError("Score outside expected range")
            return {"engine": engine, **result}
        except Exception as exc:
            # Never log submitted text or request payloads.
            log.warning("%s unavailable (%s), using standalone", engine, type(exc).__name__)
    if engine == "v4":
        # Preserve the exact fixed formula even if local V4 inference fails.
        legacy = backup["score"]
        components = {name: legacy[field] for name, field in (
            ("skill_match", "skill_match_score"), ("semantic_similarity", "semantic_score"),
            ("experience_match", "experience_score"), ("education_match", "education_score"))}
        weights = {"skill_match": .40, "semantic_similarity": .30, "experience_match": .20, "education_match": .10}
        return {"engine": "standalone", "score": round(sum(weights[key] * value for key, value in components.items()), 2),
                "components": components, "weights": weights}
    return {"engine": "standalone", "score": backup["score"]["overall_score"]}
