"""Rule-based JD matching engine scoring parsed resumes against dispatch jd_snapshot_json."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from rapidfuzz import fuzz

# Configurable scoring weights (sum = 100)
JD_MATCH_WEIGHTS: dict[str, int] = {
    "mandatory_skills": 40,
    "good_to_have_skills": 15,
    "experience_range": 20,
    "location_work_mode": 10,
    "notice_period": 10,
    "budget_fit": 5,
}

SKILL_SYNONYMS: dict[str, str] = {
    "js": "javascript",
    "javascript": "javascript",
    "ts": "typescript",
    "typescript": "typescript",
    "k8s": "kubernetes",
    "kubernetes": "kubernetes",
    "py": "python",
    "python": "python",
    "pg": "postgresql",
    "postgres": "postgresql",
    "postgresql": "postgresql",
    "reactjs": "react",
    "react.js": "react",
    "react": "react",
    "nodejs": "node.js",
    "node.js": "node.js",
    "node": "node.js",
    "aws": "amazon web services",
    "amazon web services": "amazon web services",
    "gcp": "google cloud platform",
    "google cloud": "google cloud platform",
    "c++": "cpp",
    "cpp": "cpp",
    "c#": "csharp",
    "csharp": "csharp",
    "sql server": "mssql",
    "mssql": "mssql",
}


def compute_jd_snapshot_hash(jd_snapshot_json: str | dict[str, Any] | None) -> str:
    raw = jd_snapshot_json if isinstance(jd_snapshot_json, str) else json.dumps(jd_snapshot_json or {}, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:16]


def _norm_skill(s: str) -> str:
    cleaned = re.sub(r"\s+", " ", str(s or "").strip().lower())
    return SKILL_SYNONYMS.get(cleaned, cleaned)


def _split_skills(val: Any) -> list[str]:
    if isinstance(val, list):
        items = [str(x).strip() for x in val if str(x).strip()]
    elif isinstance(val, str):
        items = [x.strip() for x in re.split(r"[,;/|\n]+", val) if x.strip()]
    else:
        items = []
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        k = _norm_skill(item)
        if k and k not in seen:
            seen.add(k)
            out.append(item)
    return out


def _skill_matches(req_skill: str, cand_skills_norm: list[str]) -> bool:
    rk = _norm_skill(req_skill)
    if not rk:
        return False
    for ck in cand_skills_norm:
        if rk == ck or rk in ck or ck in rk:
            return True
        if fuzz.token_sort_ratio(rk, ck) >= 88:
            return True
    return False


def _parse_exp_range(jd: dict[str, Any]) -> tuple[float | None, float | None]:
    raw = str(jd.get("experience_range") or jd.get("overall_experience") or jd.get("relevant_experience") or jd.get("experience") or "").strip()
    if not raw:
        return None, None
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", raw)]
    if len(nums) >= 2:
        return min(nums[0], nums[1]), max(nums[0], nums[1])
    if len(nums) == 1:
        return nums[0], nums[0] + 3.0
    return None, None


def _parse_vendor_budget_monthly_inr(snapshot: str) -> tuple[float | None, str]:
    raw = str(snapshot or "").strip()
    if not raw:
        return None, "missing"
    low = raw.lower()
    # Skip bill-rate / hourly / daily snapshots when comparing against candidate CTC
    if any(tok in low for tok in ("/hr", "per hour", "hourly", "/day", "daily", "bill rate", "rate")):
        return None, "bill_rate_not_ctc"
    if not any(tok in low for tok in ("inr", "₹", "rs", "lpa", "lakh", "month", "pm", "p.m", "annum", "year")):
        return None, "unknown_currency_or_period"
    m = re.search(r"(\d+(?:\.\d+)?)", raw.replace(",", ""))
    if not m:
        return None, "unparseable"
    val = float(m.group(1))
    if "lakh" in low or "lpa" in low:
        return (val * 100000.0) / 12.0 if "lpa" in low else val * 100000.0, "ok"
    if "annum" in low or "year" in low or "p.a" in low:
        return (val * 100000.0 if val < 1000 else val) / 12.0, "ok"
    if "month" in low or "/pm" in low or "p.m" in low or val >= 10000:
        return (val * 1000.0 if ("k" in low and val < 1000) else val), "ok"
    return None, "unknown_currency_or_period"


def score_resume_against_jd(
    *,
    resume_fields: dict[str, Any],
    jd_snapshot: dict[str, Any] | str | None,
    vendor_budget_snapshot: str | None,
    weights: dict[str, int] | None = None,
) -> dict[str, Any]:
    """
    Compute deterministic 0-100 JD match score against dispatch jd_snapshot_json.
    Never exposes any vendor or client budget amount in explanation or output.
    """
    w = dict(weights or JD_MATCH_WEIGHTS)
    if isinstance(jd_snapshot, str):
        try:
            jd = json.loads(jd_snapshot) if jd_snapshot.strip() else {}
        except Exception:
            jd = {}
    else:
        jd = dict(jd_snapshot or {})

    cand_skills_raw = resume_fields.get("skills") or []
    cand_skills_norm = [_norm_skill(s) for s in _split_skills(cand_skills_raw)]

    mandatory = _split_skills(jd.get("mandatory_skills") or jd.get("skills") or [])
    good_to_have = _split_skills(jd.get("good_to_have_skills") or [])

    matched_mandatory = [s for s in mandatory if _skill_matches(s, cand_skills_norm)]
    missing_mandatory = [s for s in mandatory if s not in matched_mandatory]
    matched_good = [s for s in good_to_have if _skill_matches(s, cand_skills_norm)]
    missing_good = [s for s in good_to_have if s not in matched_good]

    ratios: dict[str, float] = {}
    active_weights: dict[str, float] = {}

    # 1. Mandatory skills
    if mandatory:
        ratios["mandatory_skills"] = len(matched_mandatory) / len(mandatory)
        active_weights["mandatory_skills"] = float(w["mandatory_skills"])
    else:
        ratios["mandatory_skills"] = 1.0
        active_weights["mandatory_skills"] = float(w["mandatory_skills"])

    # 2. Good-to-have skills
    if good_to_have:
        ratios["good_to_have_skills"] = len(matched_good) / len(good_to_have)
        active_weights["good_to_have_skills"] = float(w["good_to_have_skills"])

    # 3. Experience range
    exp_min, exp_max = _parse_exp_range(jd)
    cand_exp = resume_fields.get("total_experience_years")
    if exp_min is not None and cand_exp is not None:
        ce = float(cand_exp)
        if exp_min <= ce <= exp_max:
            ratios["experience_range"] = 1.0
            exp_note = f"{ce:g} yrs fits {exp_min:g}-{exp_max:g} yrs."
        else:
            gap = min(abs(ce - exp_min), abs(ce - exp_max))
            ratios["experience_range"] = max(0.0, 1.0 - (gap / max(exp_max, 2.0)))
            exp_note = f"{ce:g} yrs vs {exp_min:g}-{exp_max:g} yrs required."
        active_weights["experience_range"] = float(w["experience_range"])
    else:
        exp_note = "Experience not compared."

    # 4. Location / work mode
    jd_loc = str(jd.get("location") or "").strip().lower()
    cand_loc = str(resume_fields.get("location") or "").strip().lower()
    if jd_loc:
        if "remote" in jd_loc or (cand_loc and (cand_loc in jd_loc or jd_loc in cand_loc or fuzz.token_sort_ratio(cand_loc, jd_loc) >= 85)):
            ratios["location_work_mode"] = 1.0
        elif cand_loc:
            ratios["location_work_mode"] = 0.25
        else:
            ratios["location_work_mode"] = 0.0
        active_weights["location_work_mode"] = float(w["location_work_mode"])

    # 5. Notice period
    cand_np = resume_fields.get("notice_period_days")
    jd_np_raw = jd.get("max_notice_period_days") or jd.get("notice_period_days") or jd.get("notice_period") or 45
    if isinstance(jd_np_raw, str):
        m_np = re.search(r"(\d+)", jd_np_raw)
        jd_np = int(m_np.group(1)) if m_np else (0 if "immediate" in jd_np_raw.lower() else 45)
    else:
        try:
            jd_np = int(jd_np_raw)
        except Exception:
            jd_np = 45
    if cand_np is not None:
        cnp = int(cand_np)
        if cnp <= jd_np:
            ratios["notice_period"] = 1.0
        elif cnp <= jd_np + 15:
            ratios["notice_period"] = 0.6
        else:
            ratios["notice_period"] = 0.2
        active_weights["notice_period"] = float(w["notice_period"])
        np_note = f"Notice {cnp} days."
    else:
        np_note = "Notice not provided."

    # 6. Budget fit (never expose amount; redistribute weight if not comparable)
    vb_monthly, vb_status = _parse_vendor_budget_monthly_inr(str(vendor_budget_snapshot or ""))
    exp_lpa = resume_fields.get("expected_ctc_lpa")
    if vb_status == "ok" and vb_monthly is not None and exp_lpa is not None:
        exp_monthly = (float(exp_lpa) * 100000.0) / 12.0
        if exp_monthly <= vb_monthly:
            ratios["budget_fit"] = 1.0
            budget_label = "within budget"
        else:
            ratios["budget_fit"] = 0.0
            budget_label = "above budget"
        active_weights["budget_fit"] = float(w["budget_fit"])
    else:
        budget_label = "not compared"

    total_active_w = sum(active_weights.values()) or 1.0
    score_val = sum(ratios[k] * (active_weights[k] / total_active_w) * 100.0 for k in active_weights)
    final_score = round(max(0.0, min(100.0, score_val)), 1)

    skill_line = (
        f"Has {len(matched_mandatory)}/{len(mandatory)} mandatory skills"
        + (f"; missing {', '.join(missing_mandatory[:3])}." if missing_mandatory else ".")
        if mandatory
        else "Mandatory skills not specified in JD."
    )
    explanation = f"{skill_line} {exp_note} {np_note} Budget: {budget_label}."

    return {
        "jd_match_score": final_score,
        "matched_skills": matched_mandatory + matched_good,
        "missing_skills": missing_mandatory + missing_good,
        "missing_mandatory_skills": missing_mandatory,
        "budget_fit_status": budget_label,
        "explanation": explanation,
        "ai_suggestion": True,
        "jd_snapshot_hash": compute_jd_snapshot_hash(jd),
    }
