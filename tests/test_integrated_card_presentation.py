"""Integrated-pathway Evidence Cards: display order only, never content.

Synthetic fixtures only. The stored item, card record and current-pipeline
cards must be unchanged; the integrated card shows its existing fields in
reading order, with the complete item kept under the Detailed AI record.
"""
import copy
import json
import re
import sys
import unittest
from html import unescape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(ROOT / 'tests'))
import evidence_cards as ec
import integrated_appraisal as ia
import print_view as pv
import reviewer_presentation as presentation
import source_verification as sv

SOURCE = ('[Page 1]\nThis study used a non-randomised pre/post design.\n'
          '[Page 4]\nThis is one of the first causal studies of its kind.')
DESIGN, CLAIM = SOURCE.split('\n')[1], SOURCE.split('\n')[3]


def record(status='established_problem', quote2=CLAIM):
    return {'overview': 'Synthetic overview.', 'extraction_limits': [], 'considerations': [{
        'question': 'Is the causal wording consistent with the stated design?',
        'status': status,
        'manuscript_reports': "Methods: 'non-randomised pre/post design'. Discussion: 'first causal studies'.",
        'why_it_matters': 'Causal wording needs justified identification assumptions.',
        'uncertainty': 'Whether the authors claim identification is unclear.',
        'reviewer_check': 'Ask whether causal identification is claimed.',
        'evidence': [{'source': 'study.pdf', 'quote': DESIGN}, {'source': 'study.pdf', 'quote': quote2}]}]}


def card_set(data=None):
    sources = {'study.pdf': SOURCE}
    _, verification = ia.present(ia.validate(data or record(), sources), sources)
    return ec.build_cards(verification.as_dict(), sources)


def plain(markup):
    return re.sub(r'\s+', ' ', unescape(re.sub(r'<[^>]+>', ' ', markup))).strip()


class IntegratedCardPresentation(unittest.TestCase):
    def test_fields_are_parsed_verbatim(self):
        card = card_set()['cards'][0]
        fields = presentation.integrated_fields(card)
        self.assertEqual(fields['why'], 'Causal wording needs justified identification assumptions.')
        self.assertEqual(fields['uncertainty'], 'Whether the authors claim identification is unclear.')
        self.assertEqual(fields['marker'], 'Concern')
        self.assertEqual(len(fields['evidence_lines']), 2)
        self.assertIn('reviewer confirmation required', fields['classification_display'])

    def test_unrecognised_lines_fall_back_to_whole_item(self):
        card = dict(card_set()['cards'][0])
        card['original'] += '\n  An unexpected line.'
        self.assertIsNone(presentation.integrated_fields(card))
        html = ec.render_card(card)
        self.assertIn('1. AI interpretation', html)
        self.assertNotIn('7. Detailed AI record', html)

    def test_current_pipeline_cards_are_not_parsed(self):
        report = '# Directly supported concerns\n- Concern: A synthetic concern.\n'
        items = sv.extract_items(report)
        result = sv.VerificationResult(report, items, {'C1': sv.Disposition('C1', 'concern', items[0].text)},
                                       status='completed', scope='complete')
        card = ec.build_cards(result.as_dict(), {'study.pdf': SOURCE})['cards'][0]
        self.assertIsNone(presentation.integrated_fields(card))
        html = ec.render_card(card)
        self.assertIn('1. Original finding', html)
        self.assertNotIn('Why it matters — AI interpretation', html)

    def test_summary_and_section_order(self):
        cards = card_set()
        before = copy.deepcopy(cards)
        html = ec.render_card(cards['cards'][0])
        summary, body = html.split('</summary>', 1)
        self.assertIn('Why it matters (AI interpretation):', plain(summary))
        self.assertIn('Causal wording needs justified identification assumptions.', plain(summary))
        heads = [plain(h) for h in re.findall(r'<h3[^>]*>(.*?)</h3>', body)]
        self.assertEqual(heads, ['1. Reviewer consideration', '2. Why it matters — AI interpretation',
                                 '3. What remains uncertain — AI assessment', '4. Located manuscript evidence',
                                 '5. What the reviewer should check', '6. Your decision'])
        self.assertIn('7. Detailed AI record', body)
        self.assertIn('8. Detailed verification record', body)
        self.assertEqual(cards, before)

    def test_no_repetition_outside_the_ai_record(self):
        body = ec.render_card(card_set()['cards'][0]).split('</summary>', 1)[1]
        outside, record_part = body.split('7. Detailed AI record', 1)
        for text in ('Causal wording needs justified identification assumptions.',
                     'Whether the authors claim identification is unclear.',
                     'Ask whether causal identification is claimed.'):
            self.assertEqual(plain(outside).count(text), 1, text)
            self.assertIn(text, plain(record_part))
        self.assertEqual(outside.count('class="sent"'), 2)

    def test_provenance_and_classification_are_preserved(self):
        card = card_set()['cards'][0]
        html = ec.render_card(card)
        self.assertIn('Location confirms the wording only', plain(html))
        self.assertIn('does not confirm the AI account', plain(html))
        self.assertIn('You remain responsible for assessing the concern', plain(html))
        self.assertIn('AI account of manuscript information:', plain(html))
        self.assertIn('Claimed problem or inconsistency', plain(html))
        self.assertIn('established problem (not independently established)', card['original'])

    def test_unauthenticated_quotation_warning_stays_visible(self):
        cards = card_set(record(quote2='A sentence that does not occur in the manuscript at all.'))
        body = ec.render_card(cards['cards'][0]).split('7. Detailed AI record', 1)[0]
        self.assertIn('Evidence warning from the AI record', body)
        self.assertIn('could not be uniquely authenticated', body)

    def test_print_follows_the_same_order(self):
        cards = card_set()
        for mode in ('summary', 'detailed'):
            page = pv.render(cards, {}, {'job_id': 'a' * 12, 'printed_at': 'x'}, mode)
            page = plain(page.split('id="print-C1"', 1)[1].split('</section>', 1)[0])
            order = ['Reviewer consideration', 'Why it matters — AI interpretation',
                     'What remains uncertain — AI assessment', 'Located manuscript evidence',
                     'What the reviewer should check', 'Reviewer decision']
            if mode == 'detailed':
                order += ['Detailed AI record', 'Verification record']
            positions = [page.find(x) for x in order]
            self.assertTrue(all(p >= 0 for p in positions), (mode, positions))
            self.assertEqual(positions, sorted(positions), mode)
            self.assertIn(DESIGN, page)


if __name__ == '__main__':
    unittest.main()
