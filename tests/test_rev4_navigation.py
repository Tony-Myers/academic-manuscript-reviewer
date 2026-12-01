"""Synthetic Revision 4 navigation, added-check record and saved-decision contracts.
Temporary stores only; no private inspection copies or model calls.
"""
import hashlib
import html
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
import computational_checks as cc  # noqa: E402
import evidence_cards as ec  # noqa: E402
import review_store as rs  # noqa: E402

JOB = 'abcdef123456'
TEXT = ('[Page 1]\nIntroduction. Participants were recruited.\n\n[Page 4]\nScores improved after training, '
        't(28) = 2.10, p = 0.40, in the intervention group.\n\n[Page 5]\nThe groups did not differ, '
        't(30) = 1.00, p = .325.')
SHA = 'a' * 64
DOCS = [{'id': 'd0', 'role': 'primary', 'source_label': 'upload.pdf', 'suffix': '.pdf', 'available': True,
         'sha256': SHA, 'original_filename': 'paper.pdf'}]
NAV = {'job_id': JOB, 'links': {}, 'documents': DOCS}
VERIFICATION = {'status': 'completed', 'scope': 'complete', 'dispositions': [
    {'label': 'C1', 'kind': 'concern', 'original': 'Group allocation is unclear.', 'verdict': 'supported',
     'outcome': 'kept_supported', 'quote': 'Participants were recruited.'}]}


def targets(fragment):
    return [json.loads(html.unescape(t)) for t in re.findall(r'data-passage="([^"]+)"', fragment)]


def card_html(page, label):
    start = page.index(f'id="card-{label}"')
    end = page.find('<details class="card', start + 10)
    return page[start:end if end > 0 else len(page)]


class ComputationalNavigation(unittest.TestCase):
    def setUp(self):
        self.sources = {'upload.pdf': TEXT}
        self.result = cc.run_checks(self.sources)
        self.cards = ec.build_cards(VERIFICATION, self.sources, (), self.result)

    def test_located_statement_and_printed_values_use_the_existing_viewer_targets(self):
        page = ec.render_html(self.cards, 'T', 'doc', None, NAV)
        found = targets(card_html(page, 'N1'))
        self.assertEqual(len(found), 2)
        statement, values = found
        for t in found:
            self.assertEqual((t['job'], t['doc'], t['sha256'], t['page']), (JOB, 'd0', SHA, 4))
            self.assertIn(t['quote'], TEXT)
        self.assertTrue(statement['quote'].startswith('Scores improved'))
        self.assertEqual(values['quote'], 't(28) = 2.10, p = 0.40')
        self.assertIn('Printed values only', card_html(page, 'N1'))
        self.assertNotIn('show-manuscript-page', card_html(page, 'N1'))

    def test_ai_cards_keep_their_show_in_manuscript(self):
        page = ec.render_html(self.cards, 'T', 'doc', None, NAV)
        found = targets(card_html(page, 'C1'))
        self.assertEqual(found[0]['quote'], 'Participants were recruited.')

    def test_without_a_stored_document_no_highlight_is_offered_and_the_reason_is_given(self):
        page = ec.render_html(self.cards, 'T', 'doc', None, dict(NAV, documents=[]))
        self.assertEqual(targets(card_html(page, 'N1')), [])
        self.assertIn('Show in manuscript is not available for this review', card_html(page, 'N1'))

    def test_an_unlocated_statement_gets_page_navigation_only(self):
        # The stored record names a statement that is not in these sources (for
        # example after a different extraction): no highlight is fabricated.
        result = json.loads(json.dumps(self.result))
        result['findings'][0]['location']['passage'] = 'A statement that is not in the extracted text, t(28) = 2.10.'
        result['findings'][0]['calculation']['matched_text'] = 'not present anywhere in the text'
        cards = ec.build_cards(VERIFICATION, self.sources, (), result)
        fragment = card_html(ec.render_html(cards, 'T', 'doc', None, NAV), 'N1')
        self.assertEqual(targets(fragment), [])
        pages = [json.loads(html.unescape(t)) for t in re.findall(r'data-page-target="([^"]+)"', fragment)]
        self.assertEqual(pages, [{'job': JOB, 'doc': 'd0', 'page': 4}])
        self.assertIn('no passage is highlighted', fragment)
        self.assertIn('Open manuscript at page 4 (no highlight)', fragment)

    def test_page_target_requires_the_same_document_binding(self):
        self.assertIsNone(ec.manuscript_page_target('other.pdf', 4, DOCS, JOB))
        self.assertIsNone(ec.manuscript_page_target('upload.pdf', 4, [dict(DOCS[0], available=False)], JOB))
        self.assertIsNone(ec.manuscript_page_target('upload.pdf', 0, DOCS, JOB))
        self.assertIsNone(ec.manuscript_page_target('upload.pdf', 4, DOCS, 'bad'))

    def test_expanded_computational_details_are_preserved(self):
        fragment = card_html(ec.render_html(self.cards, 'T', 'doc', None, NAV), 'N1')
        for text in ('Reported quantities', 'Calculation (reproducible)', 'Assumptions',
                     'Limitations and alternative explanations', 'What the reviewer should investigate',
                     "choose('N1','retain')", "confirmDecision('N1')"):
            self.assertIn(text, fragment)

    def test_intro_and_counters_distinguish_the_three_kinds(self):
        page = ec.render_html(self.cards, 'T', 'doc', None, NAV)
        self.assertIn('three kinds of card', page)
        self.assertIn('AI-record warnings', page)
        self.assertIn('computational discrepancies', page)
        self.assertIn('documentary discrepancies', page)
        self.assertIn('data-filter="computed"', page)
        self.assertIn('data-computed="1"', page)
        ai_only = ec.render_html(ec.build_cards(VERIFICATION, self.sources), 'T', 'doc', None, NAV)
        self.assertIn(ec.INTRO_TEXT_AI_ONLY, ai_only)

    def test_navigation_scripts_provide_page_navigation(self):
        js = (ROOT / 'app/passage_navigation.js').read_text()
        self.assertIn("closest('.show-manuscript-page')", js)
        self.assertIn('window.parent.showManuscriptPage', js)
        chat = (ROOT / 'app/chat.html').read_text()
        self.assertIn('async function showManuscriptPage(target)', chat)
        self.assertIn('reviewDocumentViewer.open({ job: target.job, doc: target.doc, page: target.page })', chat)


class AddedChecksRecord(unittest.TestCase):
    """A review saved without computational checks gains them without any change
    to its saved files, manifest, card fingerprint or decisions."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'QWEN_REVIEW_STORE': self.tmp.name})
        self.env.start()
        sources = {'upload.pdf': TEXT}
        cards = ec.build_cards(VERIFICATION, sources)
        job = {'status': 'complete', 'report': '# Report', 'text': TEXT, 'filename': 'paper.pdf',
               'source_verification': {'verification': VERIFICATION}, 'verification_sources': sources}
        self.manifest = rs.save_completed(JOB, job, cards=cards, manuscript_sha256=SHA)
        rs.write_decisions(JOB, self.manifest['card_fingerprint'],
                           {'C1': {'decision': 'retain', 'note': 'kept', 'confirmed_at': 't'}})
        self.folder = Path(self.tmp.name) / JOB
        self.before = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        self.result = cc.run_checks(sources)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_adding_checks_changes_no_saved_file(self):
        rs.add_computational_checks(JOB, self.result, module_sha256='x')
        after = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        self.assertEqual(set(after) - set(self.before), {rs.COMPUTATIONAL_SIDECAR})
        for name, data in self.before.items():
            self.assertEqual(after[name], data, name)
        rs.verify(JOB)

    def test_restored_review_shows_the_checks_and_keeps_decisions(self):
        rs.add_computational_checks(JOB, self.result, module_sha256='x')
        job = rs.load_job(JOB)
        self.assertEqual(job['source_verification']['computational_checks'], self.result)
        self.assertEqual(rs.read_decisions(JOB)['decisions']['C1']['decision'], 'retain')
        cards = ec.build_cards(job['source_verification']['verification'], job['verification_sources'], (),
                               job['source_verification']['computational_checks'])
        self.assertEqual([c['label'] for c in cards['cards']], ['C1', 'N1'])
        ai_only = ec.build_cards(job['source_verification']['verification'], job['verification_sources'])
        self.assertEqual(cards['cards'][0], ai_only['cards'][0])
        self.assertEqual(rs.read_manifest(JOB)['card_fingerprint'], self.manifest['card_fingerprint'])

    def test_decisions_for_computational_cards_are_accepted_with_the_same_fingerprint(self):
        rs.add_computational_checks(JOB, self.result, module_sha256='x')
        saved = rs.write_decisions(JOB, self.manifest['card_fingerprint'], {
            'C1': {'decision': 'retain', 'note': 'kept', 'confirmed_at': 't'},
            'N1': {'decision': 'revise', 'note': 'ask the authors', 'confirmed_at': 't'}})
        self.assertEqual(sorted(saved['decisions']), ['C1', 'N1'])
        with self.assertRaises(rs.StoreError):
            rs.write_decisions(JOB, self.manifest['card_fingerprint'], {'N2': {'decision': 'retain'}})

    def test_tampered_or_mismatched_records_are_ignored(self):
        rs.add_computational_checks(JOB, self.result, module_sha256='x')
        path = self.folder / rs.COMPUTATIONAL_SIDECAR
        record = json.loads(path.read_text())
        record['result']['findings'] = []
        path.write_text(json.dumps(record))
        self.assertNotIn('computational_checks', rs.load_job(JOB)['source_verification'])
        record = json.loads(rs._dump(dict(record, result=self.result,
                                          result_sha256=rs.sha256_text(json.dumps(self.result, ensure_ascii=False, sort_keys=True)),
                                          sources_sha256='0' * 64)).decode())
        path.write_text(json.dumps(record))
        self.assertNotIn('computational_checks', rs.load_job(JOB)['source_verification'])
        with self.assertRaises(rs.StoreError):
            rs.write_decisions(JOB, self.manifest['card_fingerprint'], {'N1': {'decision': 'retain'}})

    def test_adding_twice_is_refused(self):
        rs.add_computational_checks(JOB, self.result, module_sha256='x')
        with self.assertRaises(rs.StoreError):
            rs.add_computational_checks(JOB, self.result, module_sha256='x')

    def test_server_card_set_and_page_for_a_restored_review(self):
        import server
        rs.add_computational_checks(JOB, self.result, module_sha256='x')
        server.review_jobs.pop(JOB, None)
        with patch.object(server, '_persist_sessions', True):
            try:
                cards = server._evidence_card_set(JOB)
                self.assertEqual([c['label'] for c in cards['cards']], ['C1', 'N1'])
                self.assertEqual(cards['computational_checks']['findings'], 1)
                from fastapi.testclient import TestClient
                client = TestClient(server.app)
                page = client.get(f'/review/evidence-cards/{JOB}').text
                self.assertIn(self.manifest['card_fingerprint'], page)
                self.assertIn('id="card-N1"', page)
                decisions = client.get(f'/api/review/{JOB}/decisions').json()
                self.assertEqual(decisions['decisions']['C1']['note'], 'kept')
                self.assertEqual(client.get(f'/api/review/computational-checks/{JOB}').json()['findings'][0]['check'],
                                 'test_statistic_p')
            finally:
                server.review_jobs.pop(JOB, None)



if __name__ == '__main__': unittest.main()
