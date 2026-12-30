"""General, domain-agnostic regression tests for the fixed Final-ATS engine."""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

PYTHON_API_DIR = Path(__file__).resolve().parents[3]
if str(PYTHON_API_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_API_DIR))

from services.final_ats.service import _contains_term, run_final_ats

FIXED_NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


class FinalAtsRegressionTests(unittest.TestCase):
    def test_no_substring_false_positives(self):
        self.assertFalse(_contains_term("Logout button clicked by user", "Go"))
        self.assertFalse(_contains_term("Managed JavaScript SPA", "Java"))
        self.assertFalse(_contains_term("Good communication and goals", "Go"))
        self.assertTrue(_contains_term("Built backend APIs in Golang", "Go"))
        self.assertTrue(_contains_term("Skills: Python, Go, PostgreSQL", "Golang"))
        self.assertTrue(_contains_term("Built C++ and C#/.NET Core services", "C++"))
        self.assertTrue(_contains_term("Built C++ and C#/.NET Core services", "C#"))
        self.assertTrue(_contains_term("Built C++ and C#/.NET Core services", ".NET"))
        self.assertTrue(_contains_term("Deployed on K8s clusters", "Kubernetes"))
        self.assertTrue(_contains_term("NodeJS REST APIs", "Node.js"))

    def test_strong_golang_backend_candidate_scores_high_and_eligible(self):
        resume = """
Priya Sharma
priya@example.com
+91 9999999999
SUMMARY
Senior Backend Engineer building distributed systems in Golang.
EXPERIENCE
Senior Software Engineer
CloudPay
01/2020 - 12/2025
- Built secure, maintainable Go microservices handling payments.
- Worked with SQL (PostgreSQL) and NoSQL (MongoDB) in distributed systems.
- Collaborated with DevOps and SRE teams for production troubleshooting.
- Led stakeholder management across full product life cycle.
SKILLS
Golang, Microservices, PostgreSQL, MongoDB, NoSQL, Docker, Kubernetes, SRE, DevOps
EDUCATION
B.Tech in Computer Science and Engineering
IIT Delhi
2015 - 2019
"""
        jd = """
Role - Software Engineer & Senior Software Engineer
Skill - Golang
Experience - 4 to 7 years for Software Engineer
8 to 14 years for Senior Software Engineer
Role Description -
Build secure, maintainable Go microservices.
Work with SQL and NoSQL in distributed systems.
Troubleshoot across the stack with DevOps and SRE.
Stakeholder Management, Understanding of Product Life Cycle
"""
        res = run_final_ats(resume_text=resume, jd_text=jd, reference_date=FIXED_NOW)
        self.assertEqual(res["score"]["eligibility_status"], "ELIGIBLE")
        self.assertGreaterEqual(res["score"]["overall_score"], 80.0)
        self.assertGreaterEqual(res["ats"]["ats_score"], 85.0)
        self.assertGreaterEqual(res["resume"]["relevant_experience_years"], 5.9)
        self.assertEqual(res["job"]["min_years_experience"], 4.0)
        self.assertIn("Go", res["skill_gap"]["matching_skills"])
        self.assertIn("NoSQL", res["skill_gap"]["matching_skills"])
        self.assertTrue(res["ats"]["title_aligned"])

    def test_missing_primary_skill_and_qa_role_mismatch_capped_ineligible(self):
        resume = """
Alex Doe
SUMMARY
QA professional with 4+ yrs of experience in Manual and Automation Testing.
EXPERIENCE
Associate SDET
Alpha Corp
02/2026 - 09/2026
- Automated Playwright tests in TypeScript and Jenkins CI/CD.
- Executed SQL queries in Oracle SQL for data validation.
Quality Analyst
Beta Corp
09/2021 - 05/2025
- Performed REST API testing and logged out defects cleanly.
- Logout flow automated across web portals.
SKILLS
Core Java, SQL, TypeScript, Microservices Testing, Playwright, Jenkins
EDUCATION
B.Tech - Electronics/Telecommunications
XYZ Institute
2017 - 2021
"""
        jd = """
Role - Software Engineer & Senior Software Engineer
Skill - Golang
Experience - 4 to 7 years for Software Engineer
8 to 14 years for Senior Software Engineer
Role Description -
Build secure, maintainable Go microservices.
Work with SQL and NoSQL in distributed systems.
Troubleshoot across the stack with DevOps and SRE.
Stakeholder Management, Understanding of Product Life Cycle
"""
        res = run_final_ats(resume_text=resume, jd_text=jd, reference_date=FIXED_NOW)
        self.assertEqual(res["score"]["eligibility_status"], "INELIGIBLE")
        self.assertLessEqual(res["score"]["overall_score"], 35.0)
        self.assertLessEqual(res["ats"]["ats_score"], 45.0)
        self.assertIn("Go", res["skill_gap"]["missing_required"])
        self.assertIn("NoSQL", res["skill_gap"]["missing_required"])
        self.assertFalse(res["ats"]["title_aligned"])
        self.assertEqual(res["resume"]["relevant_experience_years"], 0.0)
        # Microservices Testing must NOT be full MATCH for "Build Go microservices"
        ms_eval = next(e for e in res["skill_gap"]["evidence"] if e["skill"] == "Microservices")
        self.assertEqual(ms_eval["status"], "PARTIAL_MATCH")
        self.assertEqual(ms_eval["strength"], "testing_only")

    def test_frontend_react_candidate_matches_frontend_jd(self):
        resume = """
Neha Rao
SUMMARY
Frontend Engineer building React and TypeScript applications.
EXPERIENCE
Frontend Developer
PixelCorp
Jan 2021 - Dec 2025
- Developed Next.js, React, and TypeScript UI components with Tailwind CSS.
- Implemented state management with Redux and REST API integrations.
SKILLS
React, TypeScript, JavaScript, Next.js, Tailwind CSS, Redux
EDUCATION
B.Sc in Computer Science
"""
        jd = """
Job Title: Frontend Engineer
Skill: React
Experience: minimum 3 years
Required:
TypeScript, React, Next.js
Education: Bachelor's degree in Computer Science
"""
        res = run_final_ats(resume_text=resume, jd_text=jd, reference_date=FIXED_NOW)
        self.assertEqual(res["score"]["eligibility_status"], "ELIGIBLE")
        self.assertGreaterEqual(res["score"]["overall_score"], 75.0)
        self.assertEqual(res["score"]["education_score"], 100.0)

    def test_scrum_master_not_counted_as_masters_degree(self):
        resume = """
Sam Lee
SUMMARY
Certified Scrum Master with combat sports coaching hobby and business interests.
EXPERIENCE
Project Manager
Acme
01/2020 - 12/2024
- Managed Agile projects and stakeholder management.
EDUCATION
Bachelor of Commerce
State University
CERTIFICATIONS
Scrum Master
"""
        jd = """
Job Title: Project Manager
Experience: 3+ years
Required: Agile, Stakeholder Management
Education: Master's degree in Business Administration
"""
        res = run_final_ats(resume_text=resume, jd_text=jd, reference_date=FIXED_NOW)
        self.assertLess(res["score"]["education_score"], 50.0)
        self.assertNotIn("interests", res["ats"]["irrelevant_content_flags"])

    def test_negation_and_keyword_stuffing_detected(self):
        resume = """
Jordan Kim
SUMMARY
Skilled in Python, Kubernetes, GraphQL.
EXPERIENCE
Software Engineer
DataCo
01/2022 - 12/2025
- Built backend services in Python. No experience with Kubernetes.
SKILLS
Python, Kubernetes, GraphQL
EDUCATION
B.Tech in Computer Science
"""
        jd = """
Job Title: Backend Engineer
Required: Python, Kubernetes, GraphQL
Experience: 3+ years
"""
        res = run_final_ats(resume_text=resume, jd_text=jd, reference_date=FIXED_NOW)
        ev = {e["skill"]: e for e in res["skill_gap"]["evidence"]}
        self.assertEqual(ev["Python"]["status"], "MATCH")
        self.assertEqual(ev["Kubernetes"]["status"], "NO_MATCH")
        self.assertEqual(ev["Kubernetes"]["strength"], "negative")
        self.assertEqual(ev["GraphQL"]["status"], "PARTIAL_MATCH")
        self.assertEqual(ev["GraphQL"]["strength"], "mentioned_only")

    def test_overlapping_dates_merged_and_warranty_not_experience(self):
        resume = """
Taylor West
SUMMARY
Supported hardware with 10 years warranty coverage.
EXPERIENCE
Backend Developer
CoA
01/2023 - 12/2024
- Built Python APIs.
Consultant
CoB
01/2023 - 12/2024
- Built Python ETL jobs.
EDUCATION
B.Tech in Computer Science
"""
        jd = """
Job Title: Python Developer
Skill: Python
Experience: 4+ years
"""
        res = run_final_ats(resume_text=resume, jd_text=jd, reference_date=FIXED_NOW)
        self.assertEqual(res["resume"]["years_experience"], 2.0)
        self.assertEqual(res["resume"]["overlap_months_deduped"], 24)
        self.assertEqual(res["score"]["experience_score"], 50.0)

    def test_unknown_proprietary_skill_preserved(self):
        resume = """
Chris Park
EXPERIENCE
Engineer
TechCo
01/2021 - 12/2025
- Built Python services.
EDUCATION
B.S. in Computer Science
"""
        jd = """
Role: Systems Engineer
Skill: ZephryxEngine
Experience: 3+ years
"""
        res = run_final_ats(resume_text=resume, jd_text=jd, reference_date=FIXED_NOW)
        self.assertIn("ZephryxEngine", res["job"]["primary_skills"])
        self.assertIn("ZephryxEngine", res["skill_gap"]["missing_required"])
        self.assertEqual(res["score"]["eligibility_status"], "INELIGIBLE")


if __name__ == "__main__":
    unittest.main()
