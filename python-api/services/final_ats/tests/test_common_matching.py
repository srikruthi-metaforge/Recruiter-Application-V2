import unittest
from unittest.mock import patch
import numpy as np

from services.final_ats import common_matching as common, v4


class TestCommonMatching(unittest.TestCase):
    def test_long_responsibility_preserved(self):
        req = "Prepare monthly budget variance reports for department leadership"
        groups = v4.requirements("Required Skills:\n" + req)
        self.assertIn((req,), groups["required"])
        self.assertNotEqual(groups["required"], [("Leadership",)])

    @patch.object(v4.v3, "_vectors", return_value=np.array([[1.0]]))
    def test_unfamiliar_role_context_and_unrelated_work(self, _):
        group = ("Coordinate supplier contract renewal schedules across multiple sites",)
        relevant = v4._capability_evidence(group, [("experience", "Managed supplier contract renewals and scheduled supplier meetings")], "")
        unrelated = v4._capability_evidence(group, [("experience", "Managed warehouse inventory")], "")
        self.assertGreater(relevant["credit"], .5)
        self.assertEqual(unrelated["credit"], 0)

    def test_unknown_product_version_is_not_approximately_matched(self):
        result = v4._capability_evidence(("NovaWidget XR9",), [("experience", "Configured NovaWidget XR8")], "")
        self.assertEqual(result["credit"], 0)

    @patch.object(v4.v3, "_vectors", return_value=np.array([[1.0]]))
    def test_negated_work_does_not_satisfy_capability(self, _):
        text = "Experience\n2020 - 2025\nDid not perform supplier quality audits."
        result = v4.score(text, "Required: Perform supplier quality audits")
        self.assertEqual(result["components"]["skill_match"], 0)

    def test_generic_trait_for_review(self):
        _, _, review = common.prepare_jd("Required Skills:\nSelf-motivated")
        self.assertEqual(review, ["Self-motivated"])
