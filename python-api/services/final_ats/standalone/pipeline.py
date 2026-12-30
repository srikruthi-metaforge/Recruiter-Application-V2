"""Run the standalone scoring steps on text already extracted by the upload route."""
from dataclasses import asdict

from ..resume_parser import clean_text, _guess_years_experience, _find_sections
from .ats_analyzer import analyze_ats_compatibility
from .job_parser import parse_job_description
from .matcher import compute_match
from .scoring import compute_overall_score
from .skill_extractor import extract_skills


def standalone_scores(resume_text: str, jd_text: str, titles: list[str]) -> dict:
    resume = clean_text(resume_text)
    job = parse_job_description(jd_text)
    skills = extract_skills(job.raw_text).skills
    match = compute_match(resume, job.raw_text, extract_skills(resume).skills, skills)
    years = _guess_years_experience(resume)
    score = compute_overall_score(match.skill_overlap_ratio, match.semantic_similarity,
                                  years, job.min_years_experience, resume, job.education_requirements)
    ats = analyze_ats_compatibility(resume, _find_sections(resume), skills, titles)
    return {"score": asdict(score), "ats": asdict(ats), "match": asdict(match),
            "years_experience": years}
