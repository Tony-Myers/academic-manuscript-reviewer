"""Integrated-pathway eligibility: the four states, the actual configured
context, the pathway's own prompt and reserves, and the execution record.

A deterministic stand-in counter (one token per four characters) replaces the
tokenizer so the tests run anywhere; no model is called and no image is sent."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import integrated_appraisal as ia
import integrated_eligibility as ie

REASONING = 8000
SAFETY = 512


class CharBudget:
    """Mirrors token_budget.Budget's interface with a transparent count."""
    def __init__(self, context, answer_tokens):
        self.context, self.context_source = context, 'test: configured context'
        self.request_tokens = answer_tokens + REASONING
        self.safety = SAFETY

    @property
    def prompt_cap(self):
        return self.context - self.request_tokens - self.safety

    def count(self, text):
        return (len(text) + 3) // 4

    def validate(self, text):
        n = self.count(text)
        return {'prompt_tokens': n, 'fits': n <= self.prompt_cap, 'exact': True, 'method': 'chars/4'}


def factory(context):
    return lambda answer_tokens: CharBudget(context, answer_tokens)


def reader_for(texts):
    def read(path):
        return texts[Path(path).name], [], []
    return read


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def doc(self, name, chars):
        path = self.tmp / name
        body = '[Page 1]\n' + ('The participants completed the protocol. ' * (chars // 41 + 1))[:chars]
        path.write_text(body)
        return path, body

    def assess(self, inputs, texts, context, vision=False, pages=None, backend=True):
        with patch.object(ie, 'vision_pages', lambda path, text, tables: dict(pages or {})):
            return ie.assess(inputs, vision, budget_factory=factory(context),
                             vision_backend_available=backend, reader=reader_for(texts))


class States(Fixture):
    def test_clearly_fits_is_confirmed(self):
        path, body = self.doc('small.txt', 20_000)
        r = self.assess([(path, 'small.txt')], {'small.txt': body}, 65_536)
        self.assertEqual(r['state'], ie.CONFIRMED)
        self.assertEqual(r['budget']['answer_reserve_tokens'], 6000)
        self.assertEqual(r['budget']['context_window'], 65_536)
        self.assertGreater(r['budget']['headroom_tokens'], 30_000)

    def test_prompt_is_the_pathway_prompt(self):
        path, body = self.doc('small.txt', 5_000)
        r = self.assess([(path, 'small.txt')], {'small.txt': body}, 65_536)
        expected = ia.build_prompt({'small.txt': body}, [], [])
        self.assertEqual(r['prompt_chars'], len(expected))

    def test_near_limit_uses_the_pathways_smaller_reserve_and_reports_it(self):
        path, body = self.doc('near.txt', 4 * (65_536 - 4000 - REASONING - SAFETY - len(ia.PROMPT) // 4 - 400))
        r = self.assess([(path, 'near.txt')], {'near.txt': body}, 65_536)
        self.assertEqual(r['state'], ie.CONFIRMED)
        self.assertEqual(r['budget']['answer_reserve_tokens'], 4000)
        self.assertLess(r['budget']['headroom_tokens'], 2000)
        self.assertEqual([v['answer_reserve_tokens'] for v in r['validations']], [6000, 4000])

    def test_reduced_reserve_dependence_is_identified(self):
        path, body = self.doc('near.txt', 4 * (65_536 - 4000 - REASONING - SAFETY - len(ia.PROMPT) // 4 - 400))
        near = self.assess([(path, 'near.txt')], {'near.txt': body}, 65_536)
        self.assertTrue(near['reduced_answer_reserve'])
        self.assertIn('reduced answer reserve', near['state_label'])
        self.assertIn('depends on the reduced 4,000-token answer reserve', near['explanation'])
        self.assertIn('budget policy is unchanged', near['explanation'])
        small, sbody = self.doc('small.txt', 20_000)
        fits = self.assess([(small, 'small.txt')], {'small.txt': sbody}, 65_536)
        self.assertFalse(fits['reduced_answer_reserve'])
        self.assertNotIn('reduced', fits['explanation'])

    def test_exact_count_and_conservative_estimate_are_worded_differently(self):
        import token_budget as tb
        path, body = self.doc('small.txt', 20_000)
        exact = self.assess([(path, 'small.txt')], {'small.txt': body}, 65_536)
        self.assertEqual(exact['counting']['basis'], 'exact')
        self.assertIn('exact server-tokenizer count', exact['state_label'])
        self.assertIn("exact count from the model server's tokenizer", exact['explanation'])
        self.assertNotIn('estimate', exact['explanation'])

        class Estimate(CharBudget):
            def validate(self, text):
                n = int(self.count(text) * (1 + tb.LOCAL_INFLATION))
                return {'prompt_tokens': n, 'fits': n <= self.prompt_cap, 'exact': False,
                        'method': 'local_gguf_vocabulary_replica'}
        estimate = ie.assess([(path, 'small.txt')], False, budget_factory=lambda a: Estimate(65_536, a),
                             vision_backend_available=False, reader=reader_for({'small.txt': body}))
        self.assertEqual(estimate['state'], ie.CONFIRMED)
        self.assertEqual(estimate['counting']['basis'], 'estimate')
        self.assertIn('conservative token estimate', estimate['state_label'])
        self.assertIn('not an exact server-tokenizer count', estimate['explanation'])

    def test_clearly_exceeds_is_ineligible(self):
        path, body = self.doc('big.txt', 4 * 120_000)
        r = self.assess([(path, 'big.txt')], {'big.txt': body}, 65_536)
        self.assertEqual(r['state'], ie.INELIGIBLE)
        self.assertIn('nothing is truncated or omitted', r['explanation'])

    def test_supplements_count(self):
        main, body = self.doc('main.txt', 4 * 30_000)
        supp, sbody = self.doc('s.txt', 4 * 30_000)
        alone = self.assess([(main, 'main.txt')], {'main.txt': body}, 65_536)
        both = self.assess([(main, 'main.txt'), (supp, 'Supplement 1: s.txt')],
                           {'main.txt': body, 's.txt': sbody}, 65_536)
        self.assertEqual(alone['state'], ie.CONFIRMED)
        self.assertEqual(both['state'], ie.INELIGIBLE)

    def test_actual_context_decides_not_an_assumed_32768(self):
        path, body = self.doc('mid.txt', 4 * 40_000)
        small = self.assess([(path, 'mid.txt')], {'mid.txt': body}, 32_768)
        large = self.assess([(path, 'mid.txt')], {'mid.txt': body}, 131_072)
        self.assertEqual(small['state'], ie.INELIGIBLE)
        self.assertEqual(large['state'], ie.CONFIRMED)
        self.assertEqual(large['budget']['context_window'], 131_072)

    def test_vision_pages_make_a_near_limit_manuscript_provisional(self):
        path, body = self.doc('paper.pdf', 4 * 46_000)
        r = self.assess([(path, 'paper.pdf')], {'paper.pdf': body}, 65_536, vision=True,
                        pages={4: 'table caption missing from structured extraction', 6: 'rotated'})
        self.assertEqual(r['state'], ie.PROVISIONAL)
        self.assertGreaterEqual(r['budget']['vision_worst_case_extra_tokens'], 2 * ie.TRANSCRIPTION_TOKENS)
        self.assertEqual([p['page'] for p in r['vision_pages_selected']], [4, 6])
        self.assertIn('confirmed only once Vision has run', r['explanation'])

    def test_vision_pages_with_ample_room_are_confirmed_including_worst_case(self):
        path, body = self.doc('paper.pdf', 4 * 10_000)
        r = self.assess([(path, 'paper.pdf')], {'paper.pdf': body}, 65_536, vision=True, pages={3: 'damaged'})
        self.assertEqual(r['state'], ie.CONFIRMED)
        self.assertTrue(r['budget']['fits_with_worst_case_vision'])

    def test_vision_off_has_no_transcription_allowance_and_exact_note(self):
        path, body = self.doc('paper.pdf', 4 * 40_000)
        r = self.assess([(path, 'paper.pdf')], {'paper.pdf': body}, 65_536, vision=False, pages={4: 'x'})
        self.assertEqual(r['state'], ie.CONFIRMED)
        self.assertEqual(r['vision_pages_selected'], [])
        expected = ia.build_prompt({'paper.pdf': body}, ['paper.pdf: ' + ie.VISION_OFF_NOTE], [])
        self.assertEqual(r['prompt_chars'], len(expected))

    def test_vision_requested_without_image_backend_is_recorded(self):
        path, body = self.doc('paper.pdf', 4 * 40_000)
        r = self.assess([(path, 'paper.pdf')], {'paper.pdf': body}, 65_536, vision=True, pages={4: 'x'}, backend=False)
        self.assertFalse(r['vision_effective'])
        self.assertEqual(r['state'], ie.CONFIRMED)

    def test_page_limit_caps_the_vision_allowance(self):
        path, body = self.doc('paper.pdf', 4 * 5_000)
        r = self.assess([(path, 'paper.pdf')], {'paper.pdf': body}, 262_144, vision=True,
                        pages={p: 'x' for p in range(1, 20)})
        self.assertEqual(len(r['vision_pages_selected']), 6)

    def test_inexact_estimate_just_over_the_limit_is_provisional_not_ineligible(self):
        import token_budget as tb

        class Estimate(CharBudget):
            def validate(self, text):
                n = int(self.count(text) * (1 + tb.LOCAL_INFLATION))
                return {'prompt_tokens': n, 'fits': n <= self.prompt_cap, 'exact': False, 'method': 'replica'}
        cap = 65_536 - 4000 - REASONING - SAFETY
        path, body = self.doc('edge.txt', 4 * (cap - len(ia.PROMPT) // 4 - 60))
        r = ie.assess([(path, 'edge.txt')], False, budget_factory=lambda a: Estimate(65_536, a),
                      vision_backend_available=False, reader=reader_for({'edge.txt': body}))
        self.assertEqual(r['state'], ie.PROVISIONAL)
        self.assertIn('exact count', r['explanation'])

    def test_counting_unavailable_is_undetermined(self):
        path, body = self.doc('small.txt', 1000)

        def broken(_answer):
            raise LookupError('no token counter available')
        r = ie.assess([(path, 'small.txt')], False, budget_factory=broken, vision_backend_available=False,
                      reader=reader_for({'small.txt': body}))
        self.assertEqual(r['state'], ie.UNDETERMINED)

    def test_policy_never_switches_or_changes_default(self):
        path, body = self.doc('big.txt', 4 * 120_000)
        r = self.assess([(path, 'big.txt')], {'big.txt': body}, 65_536)
        self.assertEqual(r['policy'], {'default_pathway_changed': False, 'automatic_pathway_switch': False,
                                       'answer_reserves_tried': [6000, 4000],
                                       'vision_transcription_tokens_per_page': 4000})


class RealDocumentReader(Fixture):
    def test_reads_with_vision_off_and_selects_pages_without_a_model(self):
        import review_pipeline as rp
        path, _ = self.doc('plain.txt', 3000)
        with patch('llm_backend.describe_image', side_effect=AssertionError('no image may be sent')):
            text, tables, notes = ie._read(path)
        self.assertIn('participants', text)
        self.assertEqual(ie.vision_pages(path, text, tables), {})


class ServerRecord(unittest.TestCase):
    def test_execution_records_selection_and_eligibility(self):
        import server
        tmp = Path(tempfile.mkdtemp())
        f = tmp / 'upload.txt'
        f.write_text('[Page 1]\nShort manuscript text for eligibility.')
        server.review_jobs['e1e2e3e4e5e6'] = {'pathway': 'current', 'filename': 'm.txt', 'supplements': [],
                                               'vision': False}
        execution = {}
        fake = {'state': ie.CONFIRMED, 'explanation': 'fits'}
        try:
            with patch.object(server, '_eligibility', return_value=fake) as called:
                server._record_pathway_selection('e1e2e3e4e5e6', execution, f)
            self.assertEqual(called.call_args[0][1], ['m.txt'])
            self.assertFalse(called.call_args[0][2])
            self.assertEqual(execution['integrated_eligibility']['state'], ie.CONFIRMED)
            self.assertEqual(execution['pathway_selection']['selected'], 'current')
            self.assertEqual(execution['pathway_selection']['default'], 'current')
            self.assertFalse(execution['pathway_selection']['automatic_switch'])
            self.assertEqual(server.review_jobs['e1e2e3e4e5e6']['pathway'], 'current')
        finally:
            server.review_jobs.pop('e1e2e3e4e5e6', None)

    def test_failure_is_recorded_not_raised(self):
        import server
        server.review_jobs['f1f2f3f4f5f6'] = {'pathway': 'integrated', 'filename': 'm.txt', 'supplements': []}
        execution = {}
        try:
            with patch.object(server, '_eligibility', side_effect=RuntimeError('boom')):
                server._record_pathway_selection('f1f2f3f4f5f6', execution, Path('/nonexistent'))
            self.assertEqual(execution['integrated_eligibility']['state'], ie.UNDETERMINED)
            self.assertEqual(execution['pathway_selection']['selected'], 'integrated')
        finally:
            server.review_jobs.pop('f1f2f3f4f5f6', None)

    def test_computational_checks_attach_only_to_completed_reviews(self):
        import server
        jid = 'c1c2c3c4c5c6'
        server.review_jobs[jid] = {'status': 'error', 'source_verification': {}, 'sources': {'m': 'x'}}
        try:
            server._attach_computational_checks(jid)
            self.assertNotIn('computational_checks', server.review_jobs[jid]['source_verification'])
            server.review_jobs[jid].update(status='complete', execution={'actual': {}},
                                           sources={'m': '[Page 2]\nScores improved, t(28) = 2.10, p = 0.40.'})
            server._attach_computational_checks(jid)
            record = server.review_jobs[jid]['source_verification']['computational_checks']
            self.assertEqual(len(record['findings']), 1)
            self.assertEqual(server.review_jobs[jid]['execution']['actual']['computational_checks']['model_calls'], 0)
        finally:
            server.review_jobs.pop(jid, None)

    def test_eligibility_endpoint_reports_without_changing_anything(self):
        import server
        from fastapi.testclient import TestClient
        fake = {'state': ie.PROVISIONAL, 'explanation': 'needs vision', 'budget': None}
        with patch.object(server, '_eligibility', return_value=fake):
            response = TestClient(server.app).post('/api/review/eligibility',
                files={'file': ('m.pdf', b'%PDF-1.4 test', 'application/pdf')}, data={'vision': '1'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['state'], ie.PROVISIONAL)


if __name__ == '__main__':
    unittest.main()
