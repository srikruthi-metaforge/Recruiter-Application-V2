import unittest
from unittest.mock import patch
from services.final_ats import v4
import numpy as np


class V4Tests(unittest.TestCase):
    @patch.object(v4.v3, "_vectors", return_value=np.array([[1.0]]))
    def test_fixed_formula(self, _):
        result = v4.score("Experience\n2020 - 2025\nBuilt Python and SQL pipelines",
                          "Required Skills: Python, SQL\nExperience: 3+ years")
        self.assertEqual(result["weights"], {"skill_match": .4, "semantic_similarity": .3,
                                             "experience_match": .2, "education_match": .1})
        self.assertEqual(result["score"], round(sum(result["components"][k]*w for k,w in result["weights"].items()),2))

    def test_unknown_supplementary_requirement(self):
        groups = v4.requirements("Mandatory Skills: Python\nDetailed JD:\nKnowledge of FluxWidget77")
        self.assertIn(("fluxwidget77",), groups["preferred"])
        self.assertIn(("Python",), groups["required"])

    def test_duty_is_not_duplicate_requirement(self):
        groups = v4.requirements("Mandatory Skills: Python\nResponsibilities:\nBuild data visualization dashboards.")
        self.assertEqual(groups["preferred"], [])

    @patch.object(v4.v3, "_vectors", return_value=np.array([[1.0]]))
    def test_explicit_relevant_minimum(self, _):
        text = "Data Engineer\nExperience\nData Engineer 2020 - 2025\nBuilt Python data pipelines"
        general = v4.score(text, "Job Title: Data Engineer\nExperience: 3+ years\nMandatory Skills: Python")
        explicit = v4.score(text, "Job Title: Data Engineer\nOverall Experience: 3+ years\nRelevant Experience: 12+ years\nMandatory Skills: Python")
        self.assertLess(explicit["components"]["experience_match"], general["components"]["experience_match"])

    def test_compound_requirements_and_non_verifiable_traits(self):
        jd = """Mandatory Skills: Python, Data Pipeline Development (ETL/ELT, Batch & Real-Time Processing)
Required Skills
• Experience in Big Data solutions, with wide knowledge of BI & Big Data tools, and IT & Cloud environments.
• Excellent oral and written communication skills
• Curious and creative mind
• Fluent English (verbal and written)"""
        groups = v4.requirements(jd)
        req = {name for group in groups["required"] for name in group}
        self.assertTrue({"Data Pipeline Development", "Batch Processing", "Real-Time Processing",
                         "Big Data Processing", "Cloud Platforms", "Business Intelligence"}.issubset(req))
        self.assertNotIn("curious", req)
        self.assertNotIn("verbal", req)
        self.assertEqual(len(v4._normalize_requirements(jd)[1]), 3)

    def test_documented_pipeline_and_batch_do_not_imply_streaming(self):
        clauses = [("experience", "Designed scalable ETL pipelines and maintained metadata."),
                   ("experience", "Supported batch processing using AWS EMR.")]
        for name in ("Data Pipeline Development", "Batch Processing", "Cloud Platforms", "Documentation"):
            self.assertEqual(v4._capability_evidence((name,), clauses, "")["credit"], 1)
        self.assertEqual(v4._capability_evidence(("Real-Time Processing",), clauses, "")["credit"], 0)

    def test_specialization_applies_to_degree_alternatives(self):
        job = {"education_requirements": ["Bachelors/masters degree in computer science"]}
        self.assertEqual(v4._education({"sections":{"education":"B.E. from College"}},job), .5)

    def test_day_month_year_employment_excludes_project_dates(self):
        text = """Experience
Data Engineer | Firm A | 05 Jan 2020 – 28 Jun 2022
Built AWS pipelines with Python and SQL.
Data Engineer | Firm B | 17 Jul 2022 – 02 Sep 2024
Developed ETL pipelines with PySpark.
Project Details
Another project | Jan 2015 – Jun 2019
Developed code.
Certification
AWS course
"""
        resume = v4.core._parse_resume_text(text)
        self.assertEqual(len(resume["roles"]), 2)
        self.assertEqual(resume["years_experience"], 4.75)
        self.assertIn("projects", resume["sections"])
        self.assertIn("certifications", resume["sections"])

    def test_partial_capability_and_python_evidence(self):
        clauses = [("skills", "Python, Batch Processing"),
                   ("experience", "Developed ETL pipelines with PySpark."),
                   ("experience", "Used Glue Data Catalog for metadata management and monitored ETL jobs.")]
        self.assertEqual(v4._capability_evidence(("Python",), clauses, "")["credit"], .9)
        self.assertEqual(v4._capability_evidence(("Documentation",), clauses, "")["credit"], .55)
        self.assertEqual(v4._capability_evidence(("Troubleshooting",), clauses, "")["credit"], .55)
        self.assertEqual(v4._capability_evidence(("Real-Time Processing",), clauses, "")["credit"], 0)
