"""V4 local ATS scorer. Fixed 40/30/20/10 formula with requirement-level evidence."""
from __future__ import annotations

import re

import numpy as np

from . import service as core, v3, v31
from .common_matching import prepare_jd, restore_groups, contextual_credit, NEGATED_WORK

REVISION = "v4-fixed-20261230-r4"
WEIGHTS = {"skill_match": 0.40, "semantic_similarity": 0.30,
           "experience_match": 0.20, "education_match": 0.10}
PREFERRED = re.compile(r"\b(?:preferred|nice[- ]to[- ]have|is a plus|desirable|bonus)\b", re.I)
REQUIREMENT_CUE = re.compile(
    r"^(?:strong\s+|good\s+|hands[- ]on\s+|proven\s+|working\s+|practical\s+)?"
    r"(?:knowledge|understanding|experience|expertise|familiarity|proficiency)\s+(?:of|in|with)\s+",
    re.I,
)
ROLE_CUE = re.compile(r"^(?:responsible for|ability to)\s+", re.I)
NOISE = re.compile(r"\b(?:years? of experience|salary|notice period|location|qualification)\b", re.I)


# Normalize capability phrases separately from vendor/product skill aliases.
# These describe documented tasks and do not imply proficiency in an unrelated tool.
CAPABILITY_PATTERNS = {
    "Data Pipeline Development": r"\b(?:develop(?:ed|ing|ment)?|build(?:ing)?|built|design(?:ed|ing)?|implement(?:ed|ing)?|maintain(?:ed|ing)?|orchestrat(?:ed|ing))\b.{0,90}\b(?:data |ETL |Spark )?pipelines?\b|\b(?:etl|data) pipeline (?:design|development|optimization)\b",
    "Big Data Processing": r"\b(?:big data|large[- ]scale data|large datasets|hadoop|spark|pyspark)\b",
    "Cloud Platforms": r"\b(?:aws|amazon web services|azure|gcp|google cloud|cloud platforms?)\b",
    "Business Intelligence": r"\b(?:business intelligence|BI reporting|Power BI|Tableau|dashboard(?:s)?|analytical reporting|analytics and reporting|reporting and analytics)\b",
    "Troubleshooting": r"\b(?:troubleshoot(?:ing|ed)?|resolved? (?:production )?(?:issues?|incidents?|errors?)|root cause analysis|debugg(?:ed|ing))\b",
    "Documentation": r"\b(?:documentation|documented|documenting|maintained metadata|maintained definitions|technical documents?)\b",
    "Communication": r"\b(?:communication|communicated|collaborated with|presented|stakeholder discussions|coordinated with)\b",
    "Problem Solving": r"\b(?:problem[- ]solving|root cause analysis|resolved? (?:production )?(?:issues?|incidents?|errors?))\b",
    "Batch Processing": r"\b(?:batch (?:data )?processing|batch (?:data )?pipelines?|batch loads?)\b",
    "Real-Time Processing": r"\b(?:real[- ]time (?:data )?(?:processing|pipelines?|streaming)|stream(?:ing)? processing|structured streaming)\b",
}
# Closely related work supports partial credit. In particular, metadata
# management is related to documentation and job monitoring is related to
# troubleshooting, but neither proves all aspects of those responsibilities.
RELATED_CAPABILITIES = {
    "Documentation": r"\b(?:metadata management|schema discovery|maintained metadata|data catalog)\b",
    "Troubleshooting": r"\b(?:monitored (?:etl|spark|pipeline|jobs)|monitoring|performance tuning|optimi[sz]ed (?:spark|pyspark|queries|jobs))\b",
    "Batch Processing": r"\b(?:incremental (?:data loading|processing)|partitioned (?:parquet|datasets)|batch data|batch)\b",
}
CAPABILITY_NAMES = {name.casefold(): name for name in CAPABILITY_PATTERNS}
REVIEW_TRAIT = re.compile(r"(?i)\b(?:curious|creative mind|fluent english|english proficiency|oral and written|verbal and written)\b")

def _normalize_requirements(jd):
    """Normalize compound task phrases before splitting lists.

    Non-verifiable personality/language claims are retained for manual review
    rather than counted as missing technical skills.
    """
    lines = []
    review_only = []
    structured = False
    for original in jd.splitlines():
        line = original.strip(" \t#•·*-–")
        header = v3.HEAD.match(line)
        if header:
            structured = header[1].lower() not in ("responsibilities", "detailed jd", "job description", "duties")
        if re.match(r"(?i)^domain specific\s*:", line) and PREFERRED.search(line):
            review_only.append(line)
        if not structured or not line or v3.META.match(line):
            lines.append(original)
            continue
        if REVIEW_TRAIT.search(line):
            review_only.append(line)
            continue
        # Preserve literal product names while removing compound sentence
        # fragments that are not distinct requirements.
        if re.search(r"(?i)experience in big data solutions.*(?:BI|cloud)", line):
            names = ["Big Data Processing"]
            if re.search(r"(?i)\bBI\b|business intelligence", line):
                names.append("Business Intelligence")
            if re.search(r"(?i)cloud", line):
                names.append("Cloud Platforms")
            lines.extend(names)
            continue
        if re.search(r"(?i)problem solving and troubleshooting skills", line):
            review_only.append("Problem solving and collaboration aptitude")
            lines.append("Troubleshooting")
            continue
        if re.search(r"(?i)documentation skills", line):
            lines.append("Documentation")
            continue
        if re.search(r"(?i)\bPL SQL/SQL\b|\bSQL\s*/\s*PL SQL\b", line):
            line = re.sub(r"(?i)\bPL SQL/SQL\b|\bSQL\s*/\s*PL SQL\b", "SQL or PL/SQL", line)
        line = re.sub(r"(?i)\bdata pipeline development\s*\(\s*ETL/ELT,\s*Batch\s*&\s*Real-Time Processing\s*\)",
                      "Data Pipeline Development, ETL or ELT, Batch Processing, Real-Time Processing", line)
        line = re.sub(r"(?i)\bbig data data processing\b", "Big Data Processing", line)
        # Capability names are canonicalized after the generic extractor.
        lines.append(line)
    return "\n".join(lines), review_only


def _capability_evidence(group, clauses, jd):
    base = v31._group_evidence(group, clauses, jd)
    best = base["credit"], base["source"]
    for name in group:
        pattern = CAPABILITY_PATTERNS.get(name)
        if not pattern:
            continue
        for section, phrase in clauses:
            if not re.search(pattern, phrase, re.I):
                continue
            if section == "certifications" or (v31.TRAINING_ONLY.search(phrase) and not v31.WORK_ACTION.search(phrase)):
                candidate = (.4, "training")
            elif section in ("experience", "projects") or v3.ACTION.search(phrase):
                candidate = (1.0, "work")
            else:
                candidate = (.75, "listed")
            best = max(best, candidate, key=lambda match: match[0])
    for name in group:
        partial = RELATED_CAPABILITIES.get(name)
        if partial and any(section in ("experience", "projects") and re.search(partial, line, re.I)
                           for section, line in clauses):
            best = max(best, (.55, "related_work"), key=lambda match: match[0])
        # PySpark is the Python interface to Spark. Where Python is explicitly
        # listed and PySpark is demonstrated, recognize practical related use.
        if name.casefold() == "python" and base["source"] == "listed":
            if any(section in ("experience", "projects") and v3.contains(line, "PySpark")
                   and v3.ACTION.search(line) for section, line in clauses):
                best = max(best, (.90, "equivalent_context"), key=lambda match: match[0])
    return contextual_credit(group, clauses, {**base, "credit": round(best[0], 4), "source": best[1]})

def _add_group(bucket, names):
    group = tuple(dict.fromkeys(names))
    if group and frozenset(group) not in {frozenset(existing) for existing in bucket}:
        bucket.append(group)


def requirements(jd):
    """Preserve listed requirements and capture supplemental JD prose."""
    normalized, review_only = _normalize_requirements(jd)
    prepared, placeholders, _ = prepare_jd(normalized)
    groups = restore_groups(v31._requirements(prepared), placeholders)
    has_required = bool(groups["required"])
    in_duties = False
    for original in jd.splitlines():
        line = original.strip(" \t#•·*-–")
        if not line or v3.META.match(line):
            continue
        header = v3.HEAD.match(line)
        if header:
            in_duties = header[1].lower() in ("responsibilities", "detailed jd", "job description", "duties")
            line = line[header.end():].strip()
        if not in_duties or not line or NOISE.search(line):
            continue
        # Detailed responsibilities contribute separately to preferred/additional
        # evidence when a formal mandatory list exists.
        bucket = groups["preferred"] if has_required or PREFERRED.search(line) else groups["required"]
        cue = REQUIREMENT_CUE.match(line) or ROLE_CUE.match(line)
        # Ordinary task prose belongs in semantic matching. Add skills from
        # detailed prose only when an explicit requirement or preference cue
        # makes them a distinct supplemental requirement.
        if has_required and not cue and not PREFERRED.search(line):
            continue
        known = list(dict.fromkeys(v3.known(line)))
        # Preserve new product/competency names after explicit requirement cues,
        # even when the name has never appeared in the taxonomy.
        if cue and not known:
            phrase = re.split(r"\s+(?:for|to|which|since)\s+|[.;]", line[cue.end():], maxsplit=1)[0].strip()
            phrase = re.sub(r"\s+is a plus$", "", phrase, flags=re.I).strip()
            if 1 <= len(phrase.split()) <= 7 and len(phrase) <= 80:
                known = [phrase.lower()]
        for name in known:
            if not any(name in group for group in groups["required"] + groups["preferred"]):
                _add_group(bucket, (name,))
    for bucket, items in groups.items():
        unique = []
        for group in items:
            canonical = tuple(dict.fromkeys(CAPABILITY_NAMES.get(name.casefold(), name) for name in group))
            _add_group(unique, canonical)
        groups[bucket] = unique
    return groups


def _role_relevance(resume, job, groups, evidence):
    """Estimate role alignment without treating transferable time as verified."""
    title_domains = v3.domains(" ".join(job["titles"]))
    title_overlap = bool(title_domains & v3.domains(resume["title_corpus"]))
    direct = sum(row["source"] == "work" for row in evidence) / max(1, len(evidence))
    credit = sum(row["credit"] for row in evidence) / max(1, len(evidence))
    _, verified = v3.experience(resume, job, groups, title_domains, direct) if groups else (None, 0.0)
    return title_overlap, direct, credit, verified


def _experience(resume, job, jd, groups, evidence):
    total = resume["years_experience"]
    relevant_min = job["min_years_experience"]
    overall_min = job["min_total_years"]
    # "Experience: 10–13 years" is a general duration requirement. Count the
    # documented total and use role alignment, avoiding a second penalty for
    # the same missing technologies. Explicit relevant experience remains separate.
    explicitly_relevant = bool(re.search(r"(?im)^\s*relevant\s+exp(?:erience)?\b|\b\d+\+?\s+years?(?:\s+of)?\s+relevant\s+experience\b", jd))
    if relevant_min and not explicitly_relevant:
        overall_min = overall_min or relevant_min
        relevant_min = None
    aligned, direct, credit, verified = _role_relevance(resume, job, groups, evidence)
    if not relevant_min and not overall_min:
        return 0.70, verified, "not_specified"
    if total is None:
        return 0.50, verified, "duration_unverified"
    duration = min(1.0, total / overall_min) if overall_min else 1.0
    if not relevant_min:
        specific_resume = v3.domains(resume["title_corpus"]) - {"software_engineering"}
        specific_job = v3.domains(" ".join(job["titles"])) - {"software_engineering"}
        # Specialized titles in distinct fields support transferable experience,
        # with partial credit even when they share tools. Generic titles can
        # establish alignment through demonstrated technical evidence.
        if specific_resume and specific_job and not specific_resume & specific_job:
            role_fit = max(.30, min(.80, credit))
        else:
            role_fit = 1.0 if aligned or direct >= .75 else max(.25, min(1.0, credit + .2))
        return duration * role_fit, verified, "general_duration_and_role"
    # Reuse V3.1's explicit relevant duration estimation.
    ratio, _, basis = v31._experience(resume, job, groups, evidence)
    return min(duration, ratio), verified, basis


def _semantic(text, jd, job, groups):
    document_score = v31._semantic(text, jd, job)
    # Compare each requirement phrase to its most relevant resume passage.
    # This is semantic similarity, independent of the skill-credit calculation.
    passages = v3._vectors(text)
    similarities = []
    possible = 0.0
    for bucket, items in groups.items():
        weight = 1.0 if bucket == "required" else 0.5
        for group in items:
            if not group:
                continue
            score = max(float((passages @ v3._vectors(name).T).max()) for name in group)
            similarities.append(weight * float(np.clip(score, 0, 1)))
            possible += weight
    return .85 * document_score + .15 * sum(similarities) / possible if possible else document_score


def _education(resume, job):
    # Carry a common specialization across degree alternatives. "Bachelor's /
    # master's in CS" requires CS for either degree, not an unrestricted bachelor's.
    if not job["education_requirements"]:
        return .70
    alternatives = []
    for line in job["education_requirements"]:
        _, _, common_field = core._parse_degree_info(line)
        for part in re.split(r"/|\bor\b", line, flags=re.I):
            level, _, field = core._parse_degree_info(part)
            if level:
                alternatives.append(part + (" in " + common_field if common_field and not field else ""))
    if not alternatives:
        return .70
    return max((core._education_score(resume["sections"], [degree])[0] or 0.0)
               for degree in alternatives) / 100


def score(resume_text: str, jd_text: str) -> dict:
    text = v3.clean(resume_text)
    text = re.sub(r"(?im)^\s*(?:phone|mobile|contact number|telephone)\s*[:–-].*$", "", text)
    jd = re.sub(r"(?im)^exp\s*[-:]", "Experience:", core._clean_text(jd_text))
    job = core._parse_job_text(jd)
    groups = requirements(jd)
    resume = core._parse_resume_text(text)
    clauses = [(section, line) for section, line in v31._positive_clauses(resume["sections"])
               if not NEGATED_WORK.search(line)]
    evidence = {bucket: [_capability_evidence(group, clauses, jd) for group in items]
                for bucket, items in groups.items()}
    required, preferred = evidence["required"], evidence["preferred"]
    denominator = len(required) + .5 * len(preferred)
    skill_ratio = (sum(row["credit"] for row in required) +
                   .5 * sum(row["credit"] for row in preferred)) / denominator if denominator else 0.0
    exp_ratio, verified, basis = _experience(resume, job, jd, groups["required"], required)
    components = {
        "skill_match": round(skill_ratio * 100, 2),
        "semantic_similarity": round(_semantic(text, jd, job, groups) * 100, 2),
        "experience_match": round(exp_ratio * 100, 2),
        "education_match": round(_education(resume, job) * 100, 2),
    }
    final = round(sum(WEIGHTS[name] * value for name, value in components.items()), 2)
    return {"score": final, "components": components, "weights": WEIGHTS.copy(),
            "scoring_revision": REVISION, "evidence": evidence, "total": resume["years_experience"],
            "relevant": verified, "experience_basis": basis, "unverified_requirements": list(dict.fromkeys(_normalize_requirements(jd)[1] + prepare_jd(_normalize_requirements(jd)[0])[2])), "minimum": job["min_years_experience"],
            "total_minimum": job["min_total_years"]}
