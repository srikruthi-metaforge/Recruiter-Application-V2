import os
import unittest
from datetime import datetime
from unittest.mock import patch
from services.final_ats import v3, service, selection


class TestV3(unittest.TestCase):
    def test_single_line_jobs_and_overlaps(self):
        r = service._parse_resume_text('Experience\nA May 2022 to Apr 2023\nB May 2023 to Apr 2026\nC June 2026 to Aug 2026\nD Aug 2026 to till now',ref_date=datetime(2026,12,30))
        self.assertEqual(len(r['roles']),4)
        self.assertEqual(r['years_experience'],4.58)
        self.assertEqual(r['overlap_months_deduped'],1)

    def test_compounds_and_novel_skill(self):
        jd = 'Mandatory Skills: Azure DevOps, BPMN / Visio, XyzJet99, SQL and Java\nPreferred: Docker'
        req = v3.requirements(jd)
        self.assertEqual(len(req['required']),5)
        self.assertIn(('BPMN','Visio'),req['required'])
        self.assertIn(('xyzjet99',),req['required'])
        self.assertEqual(req['preferred'],[('Docker',)])

    def test_equivalence_and_transfer(self):
        self.assertEqual(v3.evidence(('Siemens NX',),[('projects','Designed using NX')])[0],1)
        self.assertEqual(v3.evidence(('Azure DevOps',),[('experience','Used Jira')])[1],'related')
        self.assertEqual(v3.evidence(('Java',),[('experience','Used JavaScript')])[0],0)
        self.assertEqual(v3.evidence(('C',),[('experience','Used C++')])[0],0)
        self.assertEqual(v3.evidence(('Python',),[('experience','Never used Python')])[0],0)

    def test_no_personal_penalty(self):
        t = 'Data Engineer\nExperience\n2020 - 2024\nBuilt Python pipelines'
        self.assertEqual(v3.clean(t),v3.clean(t+'\nDate of birth: undisclosed\nMarital status: undisclosed'))

    def test_no_keyword_stuffing(self):
        self.assertEqual(v3.evidence(('Python',),[('skills','Python '*80)]),(.6,'listed'))

    def test_disjunctive_education(self):
        with patch.object(v3,'_vectors',return_value=v3.np.ones((1,1))):
            result=v3.score('Academic Credentials: \nBE from College, 2020\nSkills\nPython','Qualification: BE/B.Tech/ME/M.Tech\nRequired: Python')
            self.assertEqual(result['components']['education'],100)

    def test_disabled_and_error_fallback(self):
        for mode in ('standalone','v3'):
            with patch.dict(os.environ,ATS_ENGINE=mode),patch.object(v3,'score',side_effect=RuntimeError) as fn:
                r=selection.portal_score('resume','job',{'score':{'overall_score':61}})
                self.assertEqual(r,{'engine':'standalone','score':61})
                self.assertEqual(fn.called,mode=='v3')

    def test_late_evidence(self):
        with patch.object(v3,'_vectors',return_value=v3.np.ones((1,1))):
            r=v3.score('Experience\n'+'Work history. '*1500+'\nImplemented NovaWidget88','Required Skills: NovaWidget88')
            self.assertEqual(r['components']['required'],100)
