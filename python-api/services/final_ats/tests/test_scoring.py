"""Regression coverage for structured requirements, evidence and fallback behavior."""
import unittest
from unittest.mock import patch

from services.final_ats import service as ats


class EvidenceTests(unittest.TestCase):
    def score(self, resume, jd):
        return ats.run_final_ats(resume_text=resume, jd_text=jd)

    def test_role_dates_exclude_education_and_merge_overlaps(self):
        doc = ats._parse_resume_text("""EXPERIENCE
Developer 01/01/2021 - 31/12/2022
Built APIs.
Engineer 01/01/2022 - 31/12/2023
Developed services.
EDUCATIONAL QUALIFICATION
2015 - 2019""")
        self.assertEqual(doc["years_experience"], 3)
        self.assertEqual(doc["overlap_months_deduped"], 12)

    def test_ambiguous_tokens(self):
        for sentence, skill in [("I can build it", "CAN"), ("C++ / C#", "C"),
                                ("Booked a meeting room", "Room Database"),
                                ("JavaScript", "Java"), ("SAP FICO", "FICA")]:
            self.assertFalse(ats._contains_term(sentence, skill))
        self.assertTrue(ats._contains_term("CAN bus", "CAN"))
        self.assertTrue(ats._contains_term("Implemented FI-CA", "SAP FICA"))
        self.assertTrue(ats._contains_term("Worked on AAOS", "Android Automotive"))

    def test_mandatory_list_excludes_incidental_keywords(self):
        d = self.score("Experience\n2021 - 2024\nBuilt backend systems in Rust",
                       "Mandatory Skills:\n- Rust\nResponsibilities:\nSupport the Python team.")
        self.assertEqual(d["job"]["required_skills"], ["Rust"])
        self.assertNotIn("Python", d["skill_gap"]["missing_required"])

    def test_unknown_requirement_not_dropped(self):
        d = self.score("Experience\n2021 - 2024\nBuilt APIs in Rust",
                       "Required Skills: Rust, ExampleDeviceSDK")
        self.assertIn("ExampleDeviceSDK", d["job"]["unrecognized_requirements"])
        self.assertLess(d["ats"]["keyword_coverage_pct"], 100)
        self.assertEqual(d["score"]["eligibility_status"], "REQUIRES_REVIEW")

    def test_no_dates_no_automatic_rejection(self):
        d = self.score("Experience\nThree years of experience building Rust applications",
                       "Required: Rust\nExperience: 2 years")
        self.assertTrue(d["resume"]["experience_unknown"])
        self.assertEqual(d["score"]["eligibility_status"], "REQUIRES_REVIEW")
        self.assertNotIn("experience_match", d["score"]["weights"])

    def test_explicit_requirements_not_aliased_to_other_languages(self):
        d = self.score("Experience\n2019 - 2023\nDeveloped C++ modules.",
                       "Required: C++, QML, Qt, Ethernet")
        self.assertEqual(d["ats"]["keyword_coverage_pct"], 25)
        self.assertEqual(d["score"]["eligibility_status"], "INELIGIBLE")

    def test_empty_and_single_word_input(self):
        for text in ["", "Python", "   "]:
            with self.assertRaises(ValueError):
                ats._parse_job_text(text)

    def test_missing_model_is_visible(self):
        with patch.object(ats, "local_model", return_value=None), patch.object(
                ats, "_get_st_model", side_effect=ImportError):
            d = self.score("Skills\nPython", "Job Title: Geographer")
        self.assertFalse(d["match"]["semantic_available"])
        self.assertTrue(any("TF-IDF" in n for n in d["ats"]["notes"]))
        self.assertEqual(d["score"]["eligibility_status"], "REQUIRES_REVIEW")
        self.assertNotIn("Strong verified", str(d["feedback"]))

    def test_experience_below_minimum(self):
        d = self.score("Experience\n2020 - 2023\nDeveloped in Rust",
                       "Required: Rust\nExperience: 4 years")
        self.assertEqual(d["score"]["eligibility_status"], "REQUIRES_REVIEW")
        self.assertAlmostEqual(sum(d["score"]["weights"].values()), 1, places=3)

    def test_bluetooth_profile_not_sap_software(self):
        self.assertNotIn("sap", ats._detect_role_families("Bluetooth profiles SAP and MAP"))
        self.assertIn("sap", ats._detect_role_families("SAP IS-U Consultant"))

    def test_preferred_alone_cannot_issue_eligibility(self):
        d = self.score("Experience\n2018 - 2024\nBuilt Python applications", "Preferred Skills: Python")
        self.assertEqual(d["score"]["eligibility_status"], "REQUIRES_REVIEW")
