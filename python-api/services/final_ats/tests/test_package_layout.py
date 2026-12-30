"""Regression checks for self-contained ATS deployment."""
from pathlib import Path
import unittest

from services.final_ats import service, semantic, setup_model, resume_parser


class PackageLayoutTests(unittest.TestCase):
    def test_local_assets(self):
        package = Path(service.__file__).resolve().parent
        self.assertEqual(service.TAXONOMY_PATH, package / "data" / "skills_taxonomy.json")
        self.assertTrue(service.TAXONOMY_PATH.is_file())
        self.assertEqual(semantic.MODEL, package / "models" / "minilm")
        self.assertEqual(setup_model.DEST, semantic.MODEL)
        self.assertEqual(Path(resume_parser.__file__).resolve().parent, package)
