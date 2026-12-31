"""Single-source-of-truth ATS scoring adapter calling Final-ATS v4 directly in-process.

Replaces the legacy rule-based `jd_matcher.py` so Vendor Replies and the main
Recruiter Portal always display the exact same Final-ATS v4 score (with NO
fallback to any secondary scoring formula).
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from pymongo.database import Database

_LOG = logging.getLogger("vendor_final_ats_adapter")


def compute_jd_snapshot_hash(jd_snapshot_json: str | dict[str, Any] | None) -> str:
    raw = (
        jd_snapshot_json
        if isinstance(jd_snapshot_json, str)
        else json.dumps(jd_snapshot_json or {}, sort_keys=True)
    )
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:16]


def _format_jd_snapshot_text(jd_snapshot: str | dict[str, Any] | None) -> str:
    if isinstance(jd_snapshot, str):
        s = jd_snapshot.strip()
        if not s:
            return ""
        try:
            data = json.loads(s)
        except Exception:
            return s
    elif isinstance(jd_snapshot, dict):
        data = jd_snapshot
    else:
        return ""

    if not isinstance(data, dict):
        return ""

    lines: list[str] = []
    if data.get("job_title"):
        lines.append(f"Job Title: {data['job_title']}")
    if data.get("overall_experience"):
        lines.append(f"Experience: {data['overall_experience']}")
    if data.get("relevant_experience"):
        lines.append(f"Relevant Experience: {data['relevant_experience']}")
    if data.get("qualification"):
        lines.append(f"Education: {data['qualification']}")
    if data.get("location"):
        lines.append(f"Location: {data['location']}")
    if data.get("work_mode"):
        lines.append(f"Work Mode: {data['work_mode']}")
    if data.get("notice_period"):
        lines.append(f"Notice Period: {data['notice_period']}")

    mandatory = [str(x).strip() for x in (data.get("mandatory_skills") or []) if str(x).strip()]
    if mandatory:
        lines.append("Mandatory Skills: " + ", ".join(mandatory))

    skills = [str(x).strip() for x in (data.get("skills") or []) if str(x).strip()]
    if skills and not mandatory:
        lines.append("Required Skills: " + ", ".join(skills))

    good = [str(x).strip() for x in (data.get("good_to_have_skills") or []) if str(x).strip()]
    if good:
        lines.append("Preferred Skills: " + ", ".join(good))

    certs = [str(x).strip() for x in (data.get("preferred_certifications") or []) if str(x).strip()]
    if certs:
        lines.append("Preferred Certifications: " + ", ".join(certs))

    for extra_key in ("jd_text", "description", "full_jd", "summary", "responsibilities"):
        val = data.get(extra_key)
        if isinstance(val, str) and val.strip():
            lines.append(val.strip())
        elif isinstance(val, list):
            items = [str(x).strip() for x in val if str(x).strip()]
            if items:
                lines.append("\n".join(items))

    return "\n".join(lines).strip()


def resolve_jd_text(
    conn: Database | None,
    requirement_id: str | None,
    jd_snapshot: str | dict[str, Any] | None,
) -> str:
    """Resolve JD text from the main `requirements` document when available, else snapshot."""
    if conn is not None and requirement_id:
        req_doc = conn["requirements"].find_one(
            {"reqCode": str(requirement_id).strip(), "deletedAt": None},
            {
                "title": 1,
                "description": 1,
                "jdText": 1,
                "skillsRequired": 1,
                "goodToHaveSkills": 1,
                "experience": 1,
                "qualification": 1,
                "location": 1,
                "workMode": 1,
                "legacy": 1,
            },
        )
        if req_doc:
            # Prefer full raw JD text if present on requirement doc (matches main portal scoring)
            raw_desc = str(req_doc.get("jdText") or req_doc.get("description") or "").strip()
            parts: list[str] = []
            if req_doc.get("title"):
                parts.append(f"Job Title: {req_doc['title']}")
            if req_doc.get("experience"):
                parts.append(f"Experience: {req_doc['experience']}")
            if req_doc.get("qualification"):
                parts.append(f"Education: {req_doc['qualification']}")
            if req_doc.get("location"):
                parts.append(f"Location: {req_doc['location']}")
            if req_doc.get("workMode"):
                parts.append(f"Work Mode: {req_doc['workMode']}")
            skills_req = [str(s).strip() for s in (req_doc.get("skillsRequired") or []) if str(s).strip()]
            if skills_req:
                parts.append("Mandatory Skills: " + ", ".join(skills_req))
            good_req = [str(s).strip() for s in (req_doc.get("goodToHaveSkills") or []) if str(s).strip()]
            if good_req:
                parts.append("Preferred Skills: " + ", ".join(good_req))
            if raw_desc:
                parts.append(raw_desc)
            combined = "\n".join(parts).strip()
            if len(combined) >= 40:
                return combined

    return _format_jd_snapshot_text(jd_snapshot)


def extract_resume_text_for_ats(rf: dict[str, Any] | None) -> str:
    """Extract canonical resume text using Final-ATS's own `extract_text_from_bytes`."""
    if not rf:
        return ""
    stored_path = str(rf.get("stored_path") or "").strip()
    orig_name = str(rf.get("original_filename") or "resume.pdf").strip()
    candidates: list[Path] = []
    if stored_path:
        p = Path(stored_path)
        candidates.append(p)
        # Cross-machine tolerance: check local vendor resumes folder by filename/sha256
        local_dir = Path(__file__).resolve().parents[3] / "data" / "resumes"
        if p.name:
            candidates.append(local_dir / p.name)
    if rf.get("sha256"):
        ext = Path(orig_name).suffix.lower() or ".pdf"
        local_dir = Path(__file__).resolve().parents[3] / "data" / "resumes"
        candidates.append(local_dir / f"{rf['sha256']}{ext}")

    for cand_path in candidates:
        if cand_path.is_file():
            try:
                from services.final_ats.service import extract_text_from_bytes

                text = extract_text_from_bytes(cand_path.read_bytes(), orig_name)
                if text and text.strip():
                    return text.strip()
            except Exception as exc:
                _LOG.warning("Final-ATS extract_text failed for %s: %s", cand_path, exc)

    raw_text = str(rf.get("extracted_text") or rf.get("raw_text") or "").strip()
    return raw_text


def score_with_final_ats(
    *,
    conn: Database | None,
    requirement_id: str | None,
    jd_snapshot: str | dict[str, Any] | None,
    resume_file_doc: dict[str, Any] | None,
    resume_text_override: str | None = None,
) -> dict[str, Any]:
    """Score a vendor resume using Final-ATS v4 ONLY (no fallback formula)."""
    resume_text = (resume_text_override or "").strip() or extract_resume_text_for_ats(resume_file_doc)
    jd_text = resolve_jd_text(conn, requirement_id, jd_snapshot)

    if not resume_text:
        return {
            "jd_match_score": None,
            "scoring_engine": "final_ats_v4",
            "scoring_revision": None,
            "explanation": "Score unavailable: resume text could not be extracted.",
            "components": None,
            "weights": None,
            "coverage_pct": None,
        }

    if not jd_text:
        return {
            "jd_match_score": None,
            "scoring_engine": "final_ats_v4",
            "scoring_revision": None,
            "explanation": "Score unavailable: requirement JD text is missing.",
            "components": None,
            "weights": None,
            "coverage_pct": None,
        }

    try:
        from services.final_ats.selection import portal_score
        from services.final_ats.standalone.pipeline import standalone_scores

        standalone = standalone_scores(resume_text, jd_text, [])
        res = portal_score(resume_text, jd_text, standalone)
        final_score = round(float(res["score"]), 1)
        comps = res.get("components") or {}
        weights = res.get("weights") or {}
        engine = str(res.get("engine") or "v4")
        revision = str(res.get("scoring_revision") or engine)

        parts = []
        if comps.get("skill_match") is not None:
            parts.append(f"Skills {float(comps['skill_match']):.0f}%")
        if comps.get("semantic_similarity") is not None:
            parts.append(f"Semantic {float(comps['semantic_similarity']):.0f}%")
        if comps.get("experience_match") is not None:
            parts.append(f"Exp {float(comps['experience_match']):.0f}%")
        if comps.get("education_match") is not None:
            parts.append(f"Edu {float(comps['education_match']):.0f}%")

        exp_bits = []
        if res.get("total") is not None:
            exp_bits.append(f"Total {float(res['total']):.1f} yrs")
        if res.get("relevant") is not None:
            exp_bits.append(f"Relevant {float(res['relevant']):.1f} yrs")

        label = "Final-ATS v4" if engine == "v4" else f"Final-ATS ({engine})"
        explanation = f"{label} — {', '.join(parts)}" if parts else label
        if exp_bits:
            explanation += f" ({', '.join(exp_bits)})"

        return {
            "jd_match_score": final_score,
            "scoring_engine": f"final_ats_{engine}",
            "scoring_revision": revision,
            "explanation": explanation,
            "components": comps,
            "weights": weights,
            "total_years": res.get("total"),
            "relevant_years": res.get("relevant"),
            "coverage_pct": None,
        }
    except Exception as exc:
        _LOG.error("Final-ATS scoring failed (no fallback): %s", exc)
        return {
            "jd_match_score": None,
            "scoring_engine": "final_ats",
            "scoring_revision": None,
            "explanation": f"Score unavailable: Final-ATS error ({type(exc).__name__}).",
            "components": None,
            "weights": None,
            "coverage_pct": None,
        }
