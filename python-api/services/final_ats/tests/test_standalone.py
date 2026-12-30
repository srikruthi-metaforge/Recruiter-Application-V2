import unittest
from unittest.mock import patch

from services.final_ats.standalone.pipeline import standalone_scores


class StandaloneCompatibilityTests(unittest.TestCase):
    @patch("services.final_ats.standalone.matcher.semantic_similarity", return_value=0.6)
    def test_overall_uses_stated_years_and_full_jd_overlap(self, _):
        result = standalone_scores("4+ years of experience\nSkills\nPython",
                                   "4+ years of experience\nRequired: Python, SQL", [])
        self.assertEqual(result["years_experience"], 4)
        self.assertEqual(result["score"]["experience_score"], 100)
        self.assertEqual(result["score"]["skill_match_score"], 50)
        self.assertEqual(result["score"]["overall_score"], 65)

    @patch("services.final_ats.standalone.matcher.semantic_similarity", return_value=0.8)
    def test_title_only_affects_separate_ats_metric(self, _):
        args = ("Python developer with 6 years of experience", "Required: Python")
        a = standalone_scores(*args, [])
        b = standalone_scores(*args, ["unrelated title"])
        self.assertEqual(a["score"], b["score"])
        self.assertGreater(a["ats"]["ats_score"], b["ats"]["ats_score"])
