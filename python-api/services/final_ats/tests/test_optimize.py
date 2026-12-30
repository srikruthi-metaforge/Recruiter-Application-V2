import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from services.final_ats.optimize import verify_package, write_profile, rollback


def row(i, split, offset=0):
    skill = 60 + i % 2 * 20
    score = .4 * skill + .3 * 60 + .2 * 70 + .1 * 100
    return {
        "split": split,
        "revision": "v3.1-evidence-20261230",
        "resume_hash": f"{i+offset:064x}",
        "jd_hash": f"{1000+offset+(split=='validation'):064x}",
        "ats_score": score,
        "recruiter_score": score,
        "components_json": json.dumps(dict(skill_match=skill, semantic_similarity=60,
                                            experience_match=70, education_match=100)),
    }


def package():
    return {
        "schema": "ats-optimization-package-v1",
        "calibrationReviews": [row(i,"calibration") for i in range(10)]
            + [row(i,"validation") for i in range(10,15)],
        "unseenReviews": [row(i,"validation",100) for i in range(10)],
        "proposedWeights": [40,30,20,10],
    }


class TestOptimize(unittest.TestCase):
    def test_pass_and_rollback(self):
        result = verify_package(package())
        self.assertTrue(result["passed"])
        with TemporaryDirectory() as folder:
            path = Path(folder) / "active.json"
            write_profile(result, path)
            self.assertTrue(path.exists())
            rollback(path)
            self.assertFalse(path.exists())
            self.assertEqual(len(list(Path(folder).glob("rolled_back*"))),1)

    def test_fail_gate(self):
        p = package()
        for item in p["unseenReviews"]:
            item["recruiter_score"] = 0
        self.assertFalse(verify_package(p)["passed"])

    def test_overlap_rejected(self):
        p = package()
        p["unseenReviews"][0]["resume_hash"] = p["calibrationReviews"][0]["resume_hash"]
        with self.assertRaisesRegex(ValueError, "already|contains documents"):
            verify_package(p)

    def test_tampered_weights_rejected(self):
        p = package()
        p["proposedWeights"] = [50,20,20,10]
        with self.assertRaisesRegex(ValueError, "recomputation"):
            verify_package(p)
