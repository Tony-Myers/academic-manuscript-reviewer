"""Deterministic reviewer-facing regression cases; no inference."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import observation_accounting as oa
import manuscript_answer_presentation as mp

class Completeness(unittest.TestCase):
    def test_dynamic_counts_and_no_mutation(self):
        records = [{'stage': 'final', 'complete': False, 'records': [{'complete': i % 2 == 0} for i in range(7)]}]
        import copy
        before = copy.deepcopy(records)
        self.assertEqual(oa.completeness(records), {'total': 7, 'unresolved': 3, 'earlier_stage_warning': False})
        self.assertEqual(records, before)
    def test_older_reviews_and_earlier_warnings(self):
        self.assertIsNone(oa.completeness([]))
        self.assertIsNone(oa.completeness([{'complete': True}]))
        self.assertEqual(oa.completeness([{'stage': 'file', 'complete': False}])['total'], None)
        result = oa.completeness([{'stage': 'file', 'complete': False}, {'stage':'final','complete':True,'records':[{'complete':True}]}])
        self.assertEqual(result['unresolved'], 0)
        self.assertTrue(result['earlier_stage_warning'])

class AnswerPresentation(unittest.TestCase):
    source = 'The participants were randomly allocated to two groups. Allocation was performed using sealed envelopes. Ultrasound measurements were not performed in the laboratory during supervised testing. The distance was 24 cm.'
    def present(self, quotes=(), answer='Answer', problems=()):
        return mp.present(answer, problems, {'paper.pdf':self.source}, quotes)
    def test_exact_location_does_not_verify_interpretation(self):
        q='The participants were randomly allocated to two groups.'
        result=self.present([q])
        self.assertEqual(result['located_quotes'],[q])
        self.assertIn('Exact quotation located',result['check'])
        self.assertIn('does not verify the interpretation',result['check'])
    def test_separate_ellipsis_parts_are_located_individually(self):
        a='The participants were randomly allocated to two groups.'
        b='Allocation was performed using sealed envelopes.'
        result=self.present([a+' … '+b])
        self.assertEqual(result['located_quotes'], [a,b])
        self.assertIn('Separately located',result['check'])
    def test_missing_fragment_does_not_promote_combined_quote(self):
        result=self.present(['The participants were randomly allocated to two groups. … No blinding procedures were undertaken in this study.'])
        self.assertEqual(result['located_quotes'],[])
        self.assertNotIn('Separately located',result['check'])
    def test_near_match_and_changed_negation_are_not_support(self):
        for q in ['The participants were randomly allocated to three groups.', 'Ultrasound measurements were performed in the laboratory during supervised testing.']:
            result=self.present([q], problems=['technical score 77%'])
            self.assertEqual(result['located_quotes'],[])
            self.assertIn('support is not established',result['check'])
            self.assertNotIn('77%',result['check'])
            self.assertIn('77%',result['check_details'])
    def test_not_located(self):
        result=self.present(['Ultrasound recordings used a portable machine outdoors.'])
        self.assertIn('could not be located',result['check'])
        self.assertEqual(result['located_quotes'],[])
    def test_search_outcome_is_not_absence(self):
        result=self.present(answer='The manuscript does not specify whether this was a laboratory or field setting.')
        self.assertIn('Search outcome',result['check'])
        self.assertIn('not proof',result['check'])
        self.assertNotIn('nothing in it was verified', result['check'])
    def test_no_quote_without_search_claim(self):
        self.assertIn('No checkable quotation',self.present()['check'])
    def test_changed_number_not_located(self):
        self.assertEqual(self.present(['The distance was 42 cm.'])['located_quotes'],[])


class BrowserContracts(unittest.TestCase):
    def test_shared_investigation_and_conservative_pdf_matching(self):
        import shutil
        import subprocess
        node = shutil.which('node')
        if not node:
            self.skipTest('Node is not installed')
        root = Path(__file__).resolve().parents[1]
        subprocess.run([node, str(root / 'tests/rev4_usability_contracts.cjs')], cwd=root, check=True, capture_output=True, text=True)

if __name__ == '__main__': unittest.main()
