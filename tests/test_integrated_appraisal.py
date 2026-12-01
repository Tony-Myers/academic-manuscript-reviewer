"""Synthetic contract checks; no manuscript inference or historical writes."""
import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import integrated_appraisal as ia
import evidence_cards as ec
import llm_backend as lb
import review_links as rl

SOURCE = '[Page 1]\nThe investigators allocated participants according to their existing training groups.'


def record():
    return {'overview': 'A non-randomised comparison of existing training groups.', 'extraction_limits': [],
        'considerations': [{'question': 'Can group composition explain the reported contrast?',
            'status': 'potential_concern', 'manuscript_reports': 'Allocation followed existing groups.',
            'why_it_matters': 'Composition may affect causal interpretation.',
            'uncertainty': 'The adjustment strategy requires checking.',
            'reviewer_check': 'Inspect allocation and covariate handling.',
            'evidence': [{'source': 'study.pdf', 'quote': SOURCE.split('\n')[1]}]}]}


class IntegratedContracts(unittest.TestCase):
    def test_existing_card_and_navigation_contract(self):
        sources = {'study.pdf': SOURCE}
        report, verification = ia.present(ia.validate(record(), sources), sources)
        cards = ec.build_cards(verification.as_dict(), sources)['cards']
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]['label'], 'P1')
        self.assertEqual(cards[0]['evidence'][0]['status'], 'located')
        self.assertIn('Why it matters', cards[0]['original'])
        self.assertEqual(cards[0]['provenance']['model_verdict'], 'unresolved')
        target = ec.manuscript_target(cards[0]['evidence'][0], [{'source_label': 'study.pdf',
            'available': True, 'suffix': '.pdf', 'id': 'd0', 'sha256': 'a'*64}], 'a'*12)
        self.assertEqual(target['page'], 1)
        self.assertTrue(rl.build_links(report, verification.as_dict())['findings'])
        self.assertNotIn('decisions', verification.as_dict())

    def test_wrong_source_and_invented_quotes_stay_unverified(self):
        data = record(); data['considerations'][0]['evidence'][0]['source'] = 'other.pdf'
        sources = {'study.pdf': SOURCE, 'other.pdf': 'A different source entirely.'}
        result = ia.validate(data, sources)
        self.assertFalse(result['considerations'][0]['evidence_checks'][0]['located'])
        report, v = ia.present(result, sources)
        self.assertIn('Evidence warning', report)
        self.assertFalse(ec.build_cards(v.as_dict(), sources)['cards'][0]['evidence'])

    def test_explicit_filename_plus_location_is_audited_not_guessed(self):
        data = record(); data['considerations'][0]['evidence'][0]['source'] = 'study.pdf Table 2'
        check = ia.validate(data, {'study.pdf': SOURCE})['considerations'][0]['evidence_checks'][0]
        self.assertTrue(check['located'])
        self.assertEqual(check['bound_source'], 'study.pdf')
        self.assertEqual(check['source'], 'study.pdf Table 2')
        self.assertEqual(ia.schema({'study.pdf': SOURCE})['properties']['considerations']['items']['properties']['evidence']['items']['properties']['source']['enum'], ['study.pdf'])

    def test_exact_dedup_does_not_erase_distinct_question(self):
        data = record(); data['considerations'] *= 2
        result = ia.validate(data, {'study.pdf': SOURCE})
        self.assertEqual(len(result['considerations']), 1)
        self.assertEqual(len(result['exact_duplicates']), 1)
        data = record(); second = copy.deepcopy(data['considerations'][0])
        second['reviewer_check'] += ' Also inspect missing outcomes.'
        data['considerations'].append(second)
        self.assertEqual(len(ia.validate(data, {'study.pdf': SOURCE})['considerations']), 2)

    def test_established_classification_is_explicitly_unverified(self):
        data = record(); data['considerations'][0]['status'] = 'established_problem'
        report, v = ia.present(ia.validate(data, {'study.pdf': SOURCE}), {'study.pdf': SOURCE})
        self.assertEqual(v.items[0].label, 'C1')
        self.assertIn('not independently established', report)

    def test_missing_fields_fail_without_fabrication(self):
        data = record(); del data['considerations'][0]['uncertainty']
        with self.assertRaises(ValueError): ia.validate(data, {'study.pdf': SOURCE})

    def test_medium_is_request_local(self):
        with patch.dict('os.environ', {'LLAMA_REASONING_EFFORT': 'high'}):
            with lb.reasoning('medium'): self.assertEqual(lb.reasoning_effort(), 'medium')
            self.assertEqual(lb.reasoning_effort(), 'high')

    def test_overflow_never_generates_partial_review(self):
        class Budget:
            def validate(self, prompt): return {'fits': False}
        with patch.object(ia.tb, 'make_budget', return_value=(Budget(), [])), patch.object(lb, 'generate') as generate:
            with self.assertRaisesRegex(ValueError, 'does not fit'): ia.appraise(object(), None, {'study.pdf': SOURCE})
            generate.assert_not_called()

    def test_default_worker_still_uses_current_pipeline(self):
        import server
        job = {'thinking': False, 'status': 'running'}
        with patch.dict(server.review_jobs, {'a'*12: job}), patch.object(server, '_record_input_digests'), \
             patch.object(server, 'ensure_model'), patch.object(server, '_identity_checked_model', return_value=None), \
             patch.object(server, '_vision_capability_safe', return_value={}), \
             patch.object(server, '_persist_review'), patch.object(server, '_run_review_inner') as current, \
             patch.object(ia, 'run_job') as integrated, patch.object(server.shutil, 'rmtree'):
            server._run_review('a'*12, Path('synthetic.txt'), 'general', Path('unused'))
        current.assert_called_once()
        integrated.assert_not_called()

    def test_one_reasoning_call_and_no_verifier(self):
        class Budget:
            def validate(self, prompt): return {'fits': True}
            def receipt(self): return {'fits': True}
        with patch.object(ia.tb, 'make_budget', return_value=(Budget(), [])), patch.object(lb, 'generate', return_value=json.dumps(record())) as generate:
            ia.appraise(object(), None, {'study.pdf': SOURCE})
            self.assertEqual(generate.call_count, 1)
            self.assertEqual(generate.call_args.kwargs['max_tokens'], ia.ANSWER_TOKENS)


class PresentationRefinements(unittest.TestCase):
    def test_located_quote_does_not_promote_an_ai_classification(self):
        import reviewer_presentation as presentation
        import review_store as rs
        data = record(); data['considerations'][0]['status'] = 'established_problem'
        _, v = ia.present(ia.validate(data, {'study.pdf': SOURCE}), {'study.pdf': SOURCE})
        raw = v.as_dict(); before = copy.deepcopy(raw)
        cards = ec.build_cards(raw, {'study.pdf': SOURCE})
        card = cards['cards'][0]
        fingerprint = rs.card_fingerprint('a'*12, 'b'*64, cards['cards'])
        html = ec.render_html(cards, 'Synthetic', 'a'*12)
        self.assertIn('AI interpretation', html)
        self.assertIn('AI account of manuscript information', html)
        self.assertIn('Why it matters (AI interpretation)', html)
        self.assertIn('reviewer confirmation required', html)
        self.assertIn('Location confirms the wording only', html)
        self.assertNotIn('established problem (not independently established)', html)
        self.assertIn(SOURCE.split('\n')[1], html)
        self.assertEqual(raw, before)
        self.assertEqual(fingerprint, rs.card_fingerprint('a'*12, 'b'*64, cards['cards']))
        self.assertEqual(card['provenance']['model_verdict'], 'unresolved')
        self.assertEqual(presentation.finding_text(card).count('\n'), card['original'].count('\n'))

    def test_missing_evidence_warning_survives_display(self):
        data = record(); data['considerations'][0]['evidence'][0]['quote'] = 'Invented passage that does not occur in this manuscript.'
        _, v = ia.present(ia.validate(data, {'study.pdf': SOURCE}), {'study.pdf': SOURCE})
        card_set = ec.build_cards(v.as_dict(), {'study.pdf': SOURCE})
        html = ec.render_html(card_set, 'Synthetic', 'a'*12)
        self.assertIn('Evidence warning', html)
        self.assertIn('could not be uniquely authenticated', html)
        self.assertFalse(card_set['cards'][0]['evidence'])

    def test_current_pathway_wording_and_report_remain_unchanged(self):
        import reviewer_presentation as presentation
        import server
        report = '# Directly supported concerns\n- Concern: Inspect the synthetic analysis.\n'
        items = ia.sv.extract_items(report)
        d = ia.sv.Disposition('C1', 'concern', items[0].text)
        v = ia.sv.VerificationResult(report, items, {'C1': d}, status='completed', scope='complete')
        cards = ec.build_cards(v.as_dict(), {'study.pdf': SOURCE})
        card = cards['cards'][0]
        self.assertNotIn('assessment_origin', card)
        self.assertEqual(presentation.finding_text(card), card['original'])
        self.assertEqual(card['kind_name'], 'Concern')
        job = {'report': report, 'sources': {'study.pdf': SOURCE}, 'source_verification': {'verification': v.as_dict()}}
        with patch.object(server.rp, 'refresh_authentication_labels', side_effect=lambda text, sources: text), \
             patch.object(server.evidence_status, 'present', side_effect=lambda text, *args: text):
            self.assertEqual(server._presentation_report(job), report)


if __name__ == '__main__': unittest.main()
