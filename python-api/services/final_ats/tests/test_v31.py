import os
import unittest
from unittest.mock import patch
from services.final_ats import v31,selection

class TestV31(unittest.TestCase):
    def test_original_weights(self):
        with patch.object(v31,'_semantic',return_value=.6):
            d=v31.score('4 years of experience\nExperience\n2021 - 2025\nBuilt Python services',
                        'Job Title: Developer\nExperience: 4+ years\nRequired: Python')
        self.assertEqual(d['score'],85.0)
        self.assertEqual(d['components']['experience_match'],100)

    def test_undated_work_credit_is_not_verified_time(self):
        with patch.object(v31,'_semantic',return_value=.6):
            d=v31.score('Two years of experience\nExperience\nTwo years of experience\nBuilt Qt and QML desktop applications',
                        'Job Title: Qt Developer\nExperience: 2+ years\nRequired: Qt, QML')
        self.assertGreater(d['components']['experience_match'],0)
        self.assertEqual(d['relevant'],0)

    def test_fallback(self):
        with patch.dict(os.environ,ATS_ENGINE='v3.1'),patch.object(v31,'score',side_effect=RuntimeError):
            self.assertEqual(selection.portal_score('resume','job',{'score':{'overall_score':65}}),
                             {'engine':'standalone','score':65})

    def test_future_and_training_claims(self):
        future = v31._group_evidence(('Rust',), [('experience', 'Plans to learn Rust')], '')
        training = v31._group_evidence(('Kotlin',), [('experience', 'Completed training in Kotlin')], '')
        work = v31._group_evidence(('Kotlin',), [('experience', 'Developed Kotlin applications')], '')
        self.assertEqual(future['credit'], 0.0)
        self.assertEqual(training['credit'], 0.4)
        self.assertEqual(work['credit'], 1.0)
