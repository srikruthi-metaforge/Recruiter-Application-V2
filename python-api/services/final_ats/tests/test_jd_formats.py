"""Regression tests for recruiter JD formats and evidence boundaries."""
import unittest
from unittest.mock import patch
from services.final_ats import service as ats


@patch.object(ats, "_semantic_similarity", return_value=(0.7, True))
class ScreeningTests(unittest.TestCase):
    def score(self, jd, work="Built Python services"):
        return ats.run_final_ats(resume_text="Experience\n2020 - 2023\n" + work, jd_text=jd)

    def test_overall_minimum(self, _):
        d = self.score("Overall Experience: 8-10 years\nRelevant Experience: 2+ years\nRequired: Python")
        self.assertEqual(d["score"]["eligibility_status"], "INELIGIBLE")
        self.assertEqual(d["job"]["min_years_experience"], 2)

    def test_relevant_minimum(self, _):
        d = self.score("Overall Experience: 2-3 years\nRelevant Experience: 4+ years\nRequired: Python")
        self.assertEqual(d["score"]["eligibility_status"], "REQUIRES_REVIEW")

    def test_contrast(self, _):
        d = self.score("Required: Python, Rust", "Built Python services but never used Rust.")
        self.assertEqual(d["skill_gap"]["missing_required"], ["Rust"])
        self.assertEqual(d["resume"]["relevant_experience_years"], 3)

    def test_negative_after_comma(self, _):
        d = self.score("Required: Python, Rust", "Developed in Python, no experience with Rust.")
        self.assertEqual(d["skill_gap"]["matching_skills"], ["Python"])

    def test_markdown_job(self, _):
        d = self.score("**Position/Title:** Data Engineer\n## Mandatory Skills\n- Python\n## Responsibilities\nSupport the Java team.")
        self.assertEqual(d["job"]["required_skills"], ["Python"])
        self.assertEqual(d["job"]["titles"], ["Data Engineer"])

    def test_inline_bonus(self, _):
        d = self.score("Required Skills - Python\nNice-to-have: Rust")
        self.assertEqual(d["job"]["preferred_skills"], ["Rust"])
        self.assertEqual(d["job"]["required_skills"], ["Python"])

    def test_optional_years(self, _):
        d = self.score("Required: Python\nPreferred Skills:\n- 8+ years using Rust")
        self.assertEqual(d["score"]["eligibility_status"], "ELIGIBLE")

    def test_metadata(self, _):
        d = self.score("Required Skills: Python\nLocation: Pune, India\nNotice Period: 30 days")
        self.assertEqual(d["job"]["required_skills"], ["Python"])
