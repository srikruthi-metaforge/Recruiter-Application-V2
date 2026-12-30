"""V3.1 compatibility scoring using local, requirement-level evidence.

The standalone weights and neutral defaults are retained. Evidence extraction
is shared with V3; neither existing engine needs to be replaced.
"""
from __future__ import annotations

import re

import numpy as np

from . import service as core, v3
from .weight_profile import active_weights, weight_revision

# These expressions capture common responsibility paraphrases. They do not
# establish equivalence between distinct tools or products.
RESPONSIBILITY_ALIASES = {
    "Stakeholder Management": ("stakeholder engagement", "stakeholder discussions",
                               "collaborated with business stakeholders", "coordinated with stakeholders"),
    "Communication": ("communicated findings", "communicated analytical findings",
                      "presented findings", "communicated requirements"),
    "Facilitation Skills": ("conducted workshops", "facilitated meetings",
                            "conducted requirement elicitation sessions"),
    "Requirements Gathering": ("gathered business and reporting requirements",
                               "elicited requirements", "requirement clarification sessions"),
    "Business Process Improvement": ("workflow optimization", "process optimisation",
                                     "improved business processes"),
    "Functional Documentation": ("functional requirement documentation",
                                  "documented functional requirements"),
}

GENERIC_REQUIREMENTS = {
    "Design", "Communication", "Facilitation Skills", "Stakeholder Management",
    "Business Analysis", "Requirements Gathering", "Business Process Mapping",
    "Business Process Improvement", "Functional Documentation", "Data Analysis",
    "Change Management", "Backlog Management", "Root Cause Analysis",
}
FUTURE_LEARNING = re.compile(
    r"\b(?:plans? to|planning to|intends? to|interested in|wants? to|will learn|"
    r"looking to learn|aspir(?:e|es|ing) to learn)\b", re.I
)
TRAINING_ONLY = re.compile(
    r"\b(?:training|coursework|course|tutorial|bootcamp|certification|"
    r"certified|workshop|classroom)\b", re.I
)
WORK_ACTION = re.compile(
    r"\b(?:built|developed|implemented|deployed|configured|maintained|"
    r"integrated|designed|delivered|automated|managed|used)\b", re.I
)

STOPWORDS = frozenset("a an the and or of to for with in on experience knowledge skills ability strong good proficient".split())


def _positive_clauses(sections: dict[str, str]) -> list[tuple[str, str]]:
    return [(section, line.strip())
            for section, body in sections.items()
            if section not in ("languages", "education")
            for line in core._CLAUSE_SPLIT_RE.split(body)
            if line.strip() and not core._NEGATION_RE.search(line)
            and not FUTURE_LEARNING.search(line)]


def _contains(text: str, skill: str) -> bool:
    return v3.contains(text, skill) or any(
        core._term_regex(alias).search(text)
        for alias in RESPONSIBILITY_ALIASES.get(skill, ())
    )


def _context_tokens(text: str) -> set[str]:
    return {token for token in re.findall(r"[a-z0-9]+", text.lower())
            if len(token) >= 3 and token not in STOPWORDS}


def _direct_evidence(skill: str, clauses: list[tuple[str, str]], jd: str) -> tuple[float, str]:
    best = (0.0, "missing")
    needs_build = core._skill_requires_building(jd, skill)
    for section, line in clauses:
        if not _contains(line, skill):
            continue
        if FUTURE_LEARNING.search(line):
            continue
        if needs_build and core._TEST_ONLY_PHRASE_RE.search(line) and not core._BUILD_CONTEXT_RE.search(line):
            credit = (0.35, "testing_only")
        elif section == "certifications" or (
            TRAINING_ONLY.search(line) and not WORK_ACTION.search(line)
        ):
            credit = (0.40, "training")
        elif section in ("experience", "projects") or (
            section in ("summary", "header") and v3.ACTION.search(line)
        ):
            credit = (1.0, "work")
        else:
            credit = (0.75, "listed")
        best = max(best, credit, key=lambda match: match[0])
    return best


def _responsibility_similarity(skill: str, clauses: list[tuple[str, str]]) -> float:
    """Use similarity only for work phrases with a shared factual anchor."""
    if skill not in GENERIC_REQUIREMENTS:
        return 0.0
    tokens = _context_tokens(skill)
    if len(tokens) < 2:
        return 0.0
    # A shared token plus demonstrated context is required for semantic credit.
    passages = [line for section, line in clauses
                if section in ("experience", "projects") and v3.ACTION.search(line)
                and tokens & _context_tokens(line)]
    if not passages:
        return 0.0
    # Rank the bounded passage set locally to avoid unbounded model calls.
    passages.sort(key=lambda line: len(tokens & _context_tokens(line)), reverse=True)
    query = v3._vectors(skill)
    similarity = max(float((v3._vectors(line) @ query.T).max()) for line in passages[:8])
    if similarity < 0.72:
        return 0.0
    return min(0.70, similarity * 0.80)


def _group_evidence(group: tuple[str, ...], clauses: list[tuple[str, str]], jd: str) -> dict:
    best = (0.0, "missing")
    for skill in group:
        direct = _direct_evidence(skill, clauses, jd)
        best = max(best, direct, key=lambda match: match[0])
        if not direct[0]:
            for related in v3.DATA["related"].get(skill, []):
                related_credit, source = _direct_evidence(related, clauses, jd)
                if related_credit:
                    best = max(best, (min(0.60, related_credit * 0.60), "related"),
                               key=lambda match: match[0])
            if not best[0]:
                semantic_credit = _responsibility_similarity(skill, clauses)
                if semantic_credit:
                    best = (semantic_credit, "contextual")
    return {"requirement": " or ".join(group), "credit": round(best[0], 4), "source": best[1]}


def _requirements(jd: str) -> dict:
    groups = v3.requirements(jd)
    # Reversed alternative lists are the same requirement. Retain independent
    # mandatory requirements even when they share a word or vendor.
    for bucket, items in groups.items():
        unique = {}
        for group in items:
            unique.setdefault(frozenset(group), group)
        groups[bucket] = list(unique.values())
    return groups


def _experience(resume: dict, job: dict, groups: list[tuple[str, ...]],
                evidence: list[dict]) -> tuple[float, float, str]:
    total = resume["years_experience"]
    stated = resume["stated_years"]
    minimum = job["min_years_experience"]
    overall = job["min_total_years"]
    title_domains = v3.domains(" ".join(job["titles"]))
    direct = sum(row["source"] == "work" for row in evidence) / max(1, len(evidence))
    # Only dated role bodies that contain qualifying work evidence may count
    # towards verified relevant time. Keep the original interval boundaries.
    work_resume = dict(resume)
    work_resume["roles"] = [
        {**role, "text": "\n".join(
            line for line in core._CLAUSE_SPLIT_RE.split(role["text"])
            if not FUTURE_LEARNING.search(line)
            and not (TRAINING_ONLY.search(line) and not WORK_ACTION.search(line))
        )}
        for role in resume["roles"]
    ]
    _, verified = v3.experience(work_resume, job, groups, title_domains, direct)
    if not minimum and not overall:
        return 0.70, verified, "not_specified"
    if total is None:
        return 0.50, verified, "duration_unverified"
    total_ratio = min(1.0, total / overall) if overall else 1.0
    if not minimum:
        return total_ratio, verified, "total_experience"
    relevant_ratio = min(1.0, verified / minimum)
    # A stated duration can support partially credited relevant experience when
    # a role is aligned and work evidence exists without individual project dates.
    # Never add stated years to verified years or mark these estimates as verified.
    aligned = bool(title_domains & v3.domains(resume["title_corpus"]))
    if aligned and stated is not None and direct >= 0.5:
        estimate = min(total, stated) / minimum
        relevant_ratio = max(relevant_ratio, min(0.90, estimate * 0.90))
    elif direct >= 0.75 and not resume["exp_verified_by_dates"]:
        # Undated employment with explicit duration and demonstrated skills
        # supports an estimate even if the job title is missing or generic.
        # The reported verified duration remains unchanged.
        relevant_ratio = max(relevant_ratio, min(0.75, total / minimum * direct * 0.75))
    elif aligned and direct >= 0.5:
        relevant_ratio = max(relevant_ratio, min(0.75, total / minimum * direct))
    return min(relevant_ratio, total_ratio), verified, "verified_or_contextual"


def _education(resume: dict, job: dict) -> float:
    if not job["education_requirements"]:
        return 0.70
    alternatives = [part.strip() for line in job["education_requirements"]
                    for part in re.split(r"/|\bor\b", line, flags=re.I)
                    if core._parse_degree_info(part)[0]]
    if not alternatives:
        return 0.70
    return max((core._education_score(resume["sections"], [degree])[0] or 0.0)
               for degree in alternatives) / 100


def _semantic(text: str, jd: str, job: dict) -> float:
    relevant_jd = "\n".join(job["titles"] + [
        line for line in jd.splitlines() if not v3.META.match(line)
    ])
    similarities = v3._vectors(text) @ v3._vectors(relevant_jd).T
    return float(np.clip(similarities.max(axis=0).mean(), 0, 1))


def score(resume_text: str, jd_text: str) -> dict:
    text = v3.clean(resume_text)
    # Restrict contact removal to explicit contact entries so employment
    # date ranges survive normalization.
    text = re.sub(r"(?im)^\s*(?:phone|mobile|contact number|telephone)\s*[:–-].*$", "", text)
    jd = re.sub(r"(?im)^exp\s*[-:]", "Experience:", core._clean_text(jd_text))
    job = core._parse_job_text(jd)
    groups = _requirements(jd)
    if not groups["required"] and not groups["preferred"]:
        raise ValueError("No structured or known requirements found")

    resume = core._parse_resume_text(text)
    clauses = _positive_clauses(resume["sections"])
    required = [_group_evidence(group, clauses, jd) for group in groups["required"]]
    preferred = [_group_evidence(group, clauses, jd) for group in groups["preferred"]]
    # Preferred skills are worth half of required skills within the single
    # 40% skill component, avoiding a second project-evidence penalty.
    denominator = len(required) + 0.5 * len(preferred)
    skill_ratio = (sum(row["credit"] for row in required) +
                   0.5 * sum(row["credit"] for row in preferred)) / denominator
    exp_ratio, relevant_years, exp_basis = _experience(resume, job, groups["required"], required)
    components = {
        "skill_match": round(skill_ratio * 100, 2),
        "semantic_similarity": round(_semantic(text, jd, job) * 100, 2),
        "experience_match": round(exp_ratio * 100, 2),
        "education_match": round(_education(resume, job) * 100, 2),
    }
    weights = active_weights()
    weights.validate()
    final = round(sum(getattr(weights, component) * value
                      for component, value in components.items()), 2)
    return {
        "score": final,
        "components": components,
        "scoring_revision": weight_revision(weights),
        "evidence": {"required": required, "preferred": preferred},
        "total": resume["years_experience"],
        "relevant": relevant_years,
        "experience_basis": exp_basis,
        "minimum": job["min_years_experience"],
        "total_minimum": job["min_total_years"],
    }
