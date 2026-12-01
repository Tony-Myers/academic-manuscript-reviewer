"""Deterministic computational Evidence Cards: synthetic positives, legitimate
non-error cases that must not warn, card contract, and offline runs on saved
published manuscripts (skipped where those files are not on this machine).

No model is called, nothing is written to the review store, and no
manuscript is copied into the repository."""
import json
import math
import os
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import computational_checks as cc
import evidence_cards as ec
import review_store as rs


def run(text):
    return cc.run_checks({'doc': text})


def checks(text):
    return [f['check'] for f in run(text)['findings']]


POSITIVE = {
    'reversed_interval': '[Page 3]\nThe difference was −0.25 mm (95% CrI: 0.72 to 0.22 mm).',
    'interval_containment': '[Page 3]\nThe mean difference was 2.40 (95% CI 0.10 to 1.90).',
    't_with_df': '[Page 4]\nScores improved, t(28) = 2.10, p = 0.40.',
    'F': '[Page 4]\nThere was a main effect, F(2, 45) = 8.50, p = 0.25.',
    'chi_square': '[Page 4]\nAssociation was present, χ2(1) = 10.2, p = 0.30.',
    'z': '[Page 4]\nThe effect was z = 3.10, p = 0.20.',
    'r': '[Page 4]\nThey correlated, r(48) = .45, p = .40.',
    't_without_df': '[Page 5]\nThe difference was small (t = −0.941; g = 0.22; p = 0.632).',
    'percentage_slash': '[Page 2]\nIn total, 30/120 (40%) participants withdrew.',
    'percentage_of': '[Page 2]\nOf the cohort, 45 of 90 (35.0%) were injured.',
    'sex_partition': '[Page 2]\nWe recruited 30 participants (14 men and 12 women).',
    'allocation': '[Page 2]\nIn total, 60 participants were randomised to intervention (n = 25) or control (n = 30).',
    'percentage_change': '[Page 6]\nBody mass of the single animal increased from 50.0 kg to 60.0 kg (35%).',
}
EXPECTED = {
    'reversed_interval': 'reversed_interval', 'interval_containment': 'interval_containment',
    't_with_df': 'test_statistic_p', 'F': 'test_statistic_p', 'chi_square': 'test_statistic_p',
    'z': 'test_statistic_p', 'r': 'test_statistic_p', 't_without_df': 'test_statistic_p',
    'percentage_slash': 'count_percentage', 'percentage_of': 'count_percentage',
    'sex_partition': 'participant_accounting', 'allocation': 'participant_accounting',
    'percentage_change': 'percentage_change',
}

# Legitimate results: no warning may be raised for any of them.
LEGITIMATE = {
    'interval_contains_estimate': '[Page 3]\nThe mean difference was 1.20 (95% CI 0.10 to 2.30).',
    'negative_bound': '[Page 3]\nThe difference was −0.25 mm (95% CrI: −0.72 to 0.22 mm).',
    'rounding_at_bound': '[Page 3]\nThe ratio was 1.0 (95% CI 1.04 to 1.80).',
    'posterior_mean_hdi': '[Page 3]\nThe posterior mean was 0.30 (95% HDI 0.05 to 0.62).',
    'prediction_interval': '[Page 3]\nThe predicted value was 12.4 (95% PI 8.1 to 16.9).',
    't_consistent': '[Page 4]\nScores improved, t(28) = 2.10, p = .045.',
    't_less_than': '[Page 4]\nScores improved, t(28) = 4.10, p < .001.',
    't_p_zero_printed': '[Page 4]\nScores improved, t(28) = 6.10, p = 0.000.',
    'one_sided_value': '[Page 4]\nScores improved, t(28) = 1.80, p = .041.',
    'adjusted_p': '[Page 4]\nAfter Bonferroni correction, the pairwise comparison remained, t(28) = 2.10, p = 0.135.',
    'welch_fractional_df': '[Page 4]\nThe groups differed, t(17.3) = 2.30, p = .034.',
    'F_consistent': '[Page 4]\nThere was a main effect, F(2, 45) = 3.50, p = .039.',
    'chi_consistent': '[Page 4]\nGroups differed, χ2(2) = 7.136, p = 0.028.',
    'z_consistent': '[Page 4]\nThe effect was z = −2.350, p = 0.019.',
    'kruskal_wallis': '[Page 4]\nKruskal–Wallis H(2) = 6.10, p = .047.',
    't_without_df_in_range': '[Page 6]\nPerformance increased (t = − 4.071; g = 0.97; p = 0.01).',
    'percentage_rounded': '[Page 2]\nOf those, 11/58 (18.97%) were female.',
    'percentage_truncated': '[Page 2]\nOf those, 2/3 (66.6%) responded.',
    'sex_partition_consistent': '[Page 2]\nWe recruited 24 participants (16 men and 8 women).',
    'allocation_consistent': '[Page 2]\nIn total, 60 participants were randomised to intervention (n = 30) or control (n = 30).',
    'group_mean_change': '[Page 6]\nMean body mass increased from 70.0 kg to 72.0 kg (3.4%).',
    'percentage_change_consistent': '[Page 6]\nThe price increased from 50 to 60 (20%).',
    'cited_study': '[Page 2]\nSmith et al. reported t(10) = 2.0, p = 0.50.',
    'non_partition_groups': '[Page 2]\nWe recruited 30 participants (14 men, 12 adolescents).',
    'percentage_point_change': '[Page 6]\nAdherence increased from 40% to 50% (10%).',
    'table_row_text': ('[Page 7]\nOutcome A 12.9 ± 3.7 12.4 ± 3.8 0.460 -0.758 0.180 Outcome B 397.6 ± 114.4 '
                       '381.2 ± 113.8 0.632 -0.941 0.223 Outcome C 67.8 ± 8.9 68.9 ± 8.6 0.541 0.628 0.158'),
}


class Distributions(unittest.TestCase):
    def test_against_scipy(self):
        try:
            from scipy import stats
        except ImportError:
            self.skipTest('SciPy not installed')
        for t in (0.1, 0.94, 2.0, 4.07, 10.0):
            for df in (1, 2, 5, 17.3, 60, 500):
                self.assertAlmostEqual(cc.p_t_two_sided(t, df), 2 * stats.t.sf(t, df), places=10)
        for x in (0.5, 3.0, 7.136, 30.0):
            for df in (1, 2, 5, 40):
                self.assertAlmostEqual(cc.p_chi2_upper(x, df), stats.chi2.sf(x, df), places=10)
        for f in (0.3, 1.5, 4.2, 20.0):
            for a, b in ((1, 5), (3, 30), (7, 200)):
                self.assertAlmostEqual(cc.p_f_upper(f, a, b), stats.f.sf(f, a, b), places=10)

    def test_normal_limit(self):
        self.assertAlmostEqual(cc.p_t_two_sided(1.96, math.inf), 0.04999579, places=7)
        self.assertAlmostEqual(cc.p_z_two_sided(-2.35), 0.018773, places=5)


class SyntheticPositives(unittest.TestCase):
    def test_each_positive_case_is_detected(self):
        for name, text in POSITIVE.items():
            with self.subTest(name):
                self.assertEqual(checks(text), [EXPECTED[name]])

    def test_findings_are_conditional_and_complete(self):
        for name, text in POSITIVE.items():
            f = run(text)['findings'][0]
            with self.subTest(name):
                self.assertFalse(f['author_error_established'])
                self.assertIn(f['evidence_class'], (cc.CLASS_COMPUTATIONAL, cc.CLASS_DOCUMENTARY))
                for key in ('reported', 'assumptions', 'limitations_and_alternatives', 'investigate'):
                    self.assertTrue(f[key], key)
                self.assertTrue(f['calculation']['steps'])
                self.assertEqual(f['location']['source'], 'doc')
                self.assertIsNotNone(f['location']['page'])
                self.assertNotRegex(f['summary'].lower(), r'\berror\b|\bwrong\b|\bincorrect\b')

    def test_reversed_bounds_is_documentary_with_sign_alternative(self):
        f = run(POSITIVE['reversed_interval'])['findings'][0]
        self.assertEqual(f['evidence_class'], cc.CLASS_DOCUMENTARY)
        self.assertTrue(any('minus sign' in a for a in f['limitations_and_alternatives']))

    def test_bayesian_interval_lists_posterior_alternative(self):
        f = run('[Page 3]\nThe posterior mean was 0.20 (95% CrI: 0.57–0.94 mm).')['findings'][0]
        self.assertTrue(any('posterior' in a for a in f['limitations_and_alternatives']))

    def test_t_without_df_reports_bound_over_every_df(self):
        f = run(POSITIVE['t_without_df'])['findings'][0]
        self.assertIn('all df', f['calculation']['distribution'])
        self.assertIn('df from 1 to infinity', ' '.join(f['assumptions']))

    def test_repeated_values_are_one_finding_with_further_locations(self):
        text = POSITIVE['t_with_df'] + '\n\n[Page 9]\nAs before, scores improved, t(28) = 2.10, p = 0.40.'
        result = run(text)
        self.assertEqual(len(result['findings']), 1)
        self.assertEqual(result['findings'][0]['also_at'][0]['page'], 9)


class AcceptanceStatisticP(unittest.TestCase):
    """Sidedness, rounding, distributional assumptions and adjusted p-values."""

    def test_one_sided_compatible_values_are_never_reported(self):
        for text in ('[Page 4]\nt(28) = 1.80, p = .041.', '[Page 4]\nz = 1.70, p = .045.',
                     '[Page 4]\nr(30) = .30, p = .048.'):
            with self.subTest(text):
                result = run(text)
                self.assertEqual(result['findings'], [])
                self.assertIn('consistent with a one-sided test', result['abstentions']['test_statistic'])

    def test_explicitly_one_sided_tests_are_not_checked(self):
        self.assertEqual(checks('[Page 4]\nA one-tailed test gave t(28) = 1.20, p = .01.'), [])

    def test_reported_findings_exclude_both_sidednesses(self):
        f = run('[Page 4]\nScores improved, t(28) = 2.10, p = 0.40.')['findings'][0]
        self.assertTrue(any('one-sided range' in step for step in f['calculation']['steps']))
        self.assertTrue(any('Sidedness' in a for a in f['assumptions']))

    def test_rounding_of_statistic_and_p(self):
        # t(20) = 2.09 has p = .0496 to .0507 over the printed digits; .05 is compatible.
        self.assertEqual(checks('[Page 4]\nt(20) = 2.09, p = .05.'), [])
        self.assertEqual(checks('[Page 4]\nt(28) = 6.10, p = .000.'), [])

    def test_rounded_welch_df_is_allowed(self):
        # p for t = 2.11 at df 16.6 is just above .050; printed df 17 must not cause a warning.
        self.assertEqual(checks('[Page 4]\nThe groups differed, t(17) = 2.11, p = .051.'), [])

    def test_upper_tail_statistics_are_not_treated_as_two_sided(self):
        self.assertEqual(checks('[Page 4]\nF(1, 40) = 4.08, p = .050.'), [])
        self.assertEqual(checks('[Page 4]\nχ2(1) = 3.84, p = .050.'), [])

    def test_adjusted_p_larger_than_computed_abstains_smaller_reports(self):
        self.assertEqual(checks('[Page 4]\nHolm-adjusted, t(28) = 2.10, p = .18.'), [])
        self.assertEqual(checks('[Page 4]\nWith Greenhouse–Geisser correction, F(2, 40) = 3.40, p = .071.'), [])
        self.assertEqual(checks('[Page 4]\nHolm-adjusted, t(28) = 0.50, p = .01.'), ['test_statistic_p'])

    def test_exact_or_resampling_p_values_abstain(self):
        for text in ('[Page 4]\nUsing an exact Wilcoxon test, z = 1.80, p = 0.031.',
                     '[Page 4]\nA permutation test gave t(10) = 1.00, p = .02.',
                     '[Page 4]\nBootstrap p-values: z = 0.50, p = .03.'):
            with self.subTest(text):
                self.assertEqual(checks(text), [])


class AcceptancePosteriorIntervals(unittest.TestCase):
    """Containment is assumed only where it follows from the definitions."""

    def status(self, text):
        return run(text)['findings'][0]['status']

    def test_median_with_equal_tailed_interval_is_a_discrepancy(self):
        self.assertEqual(self.status('[Page 3]\nThe posterior median was 0.20 (95% CrI 0.57 to 0.94).'),
                         'conditional discrepancy')

    def test_mode_with_hdi_is_a_discrepancy_assuming_unimodality(self):
        f = run('[Page 3]\nThe posterior mode was 0.20 (95% HDI 0.57 to 0.94).')['findings'][0]
        self.assertEqual(f['status'], 'conditional discrepancy')
        self.assertIn('unimodal', ' '.join(f['assumptions']))

    def test_mean_or_unnamed_posterior_summary_is_not_assumed_to_be_contained(self):
        for text in ('[Page 3]\nThe posterior mean was 0.20 (95% CrI 0.57 to 0.94).',
                     '[Page 3]\nThe estimate was 0.20 (95% CrI 0.57 to 0.94).',
                     '[Page 3]\nThe posterior median was 0.20 (95% HDI 0.57 to 0.94).'):
            with self.subTest(text):
                f = run(text)['findings'][0]
                self.assertIn('not guaranteed', f['status'])
                self.assertIn('not guaranteed', f['summary'])
                self.assertIn('Containment is not assumed', ' '.join(f['assumptions']))

    def test_bootstrap_interval_is_not_assumed_to_contain_the_estimate(self):
        self.assertIn('not guaranteed', self.status('[Page 3]\nThe bootstrap estimate was 0.20 (95% CI 0.57 to 0.94).'))

    def test_synthetic_unnamed_posterior_summary_is_not_assumed(self):
        f = run('[Page 3]\nThe posterior estimate was 1.20 (95% CrI 1.57 to 1.94).')['findings'][0]
        self.assertIn('not guaranteed', f['status'])


class LegitimateCases(unittest.TestCase):
    def test_no_warning_for_legitimate_results(self):
        for name, text in LEGITIMATE.items():
            with self.subTest(name):
                self.assertEqual(checks(text), [], run(text))

    def test_abstentions_are_counted_with_reasons(self):
        self.assertIn('consistent with a one-sided test',
                      run(LEGITIMATE['one_sided_value'])['abstentions']['test_statistic'])
        self.assertIn('reported p may be adjusted for multiplicity',
                      run(LEGITIMATE['adjusted_p'])['abstentions']['test_statistic'])
        self.assertIn('group summaries: participant-level changes need not reproduce them',
                      run(LEGITIMATE['group_mean_change'])['abstentions']['percentage_change'])
        self.assertIn('statement cites other work (numbers may belong to a cited study)',
                      run(LEGITIMATE['cited_study'])['abstentions']['all'])

    def test_adjustment_does_not_hide_a_p_value_that_is_too_small(self):
        text = '[Page 4]\nAfter Bonferroni correction, t(28) = 0.50, p = 0.01.'
        self.assertEqual(checks(text), ['test_statistic_p'])

    def test_reference_list_is_not_checked(self):
        text = ('[Page 1]\nIntroduction text.\n' + 'Body sentence. ' * 40 +
                '\nReferences\n[Page 9]\nJones A. Effects, t(28) = 2.10, p = 0.40. J Sport 2020.')
        self.assertEqual(checks(text), [])

    def test_safe_run_never_raises(self):
        self.assertEqual(cc.safe_run({'doc': None})['findings'], [])
        self.assertEqual(cc.safe_run({})['findings'], [])


VERIFICATION = {'status': 'completed', 'scope': 'complete', 'dispositions': [
    {'label': 'C1', 'kind': 'concern', 'original': 'Allocation is unclear.', 'verdict': 'supported',
     'outcome': 'kept_supported'}]}


class CardContract(unittest.TestCase):
    def setUp(self):
        self.text = POSITIVE['t_with_df'] + '\n\n' + LEGITIMATE['chi_consistent']
        self.sources = {'study.pdf': self.text}
        self.result = cc.run_checks(self.sources)

    def test_reviews_without_checks_keep_identical_cards_and_fingerprint(self):
        before = ec.build_cards(VERIFICATION, self.sources)
        after = ec.build_cards(VERIFICATION, self.sources, (), None)
        self.assertEqual(before, after)
        self.assertNotIn('computational_checks', after)
        self.assertEqual(rs.card_fingerprint('abc', 'x', before['cards']), rs.card_fingerprint('abc', 'x', after['cards']))

    def test_computational_cards_are_appended_with_their_own_class(self):
        cards = ec.build_cards(VERIFICATION, self.sources, (), self.result)
        labels = [c['label'] for c in cards['cards']]
        self.assertEqual(labels, ['C1', 'N1'])
        card = cards['cards'][1]
        self.assertEqual(card['kind'], ec.COMPUTATION_KIND)
        self.assertIn('not an AI judgement', card['kind_name'])
        self.assertEqual(card['evidence'][0]['status'], 'located')
        self.assertEqual(card['provenance']['application_action'], 'computed')
        self.assertEqual(cards['computational_checks']['findings'], 1)
        self.assertEqual(cards['computational_checks']['consistent_counts'], {'test_statistic_p': 1})
        json.dumps(cards)

    def test_card_renders_with_decision_workflow_and_calculation(self):
        cards = ec.build_cards(VERIFICATION, self.sources, (), self.result)
        page = ec.render_html(cards, 'Test', 'doc', None, None)
        self.assertIn('id="card-N1"', page)
        self.assertIn("choose('N1','retain')", page)
        self.assertIn("confirmDecision('N1')", page)
        self.assertIn('Calculation (reproducible)', page)
        self.assertIn('Assumptions', page)
        self.assertIn('What the reviewer should investigate or request', page)
        self.assertIn('does not establish an author error', page)
        self.assertIn('1 concern', page)
        self.assertIn('1 computational check (application calculation; not an AI judgement)', page)
        self.assertNotIn('statement could not be re-located', page)

    def test_exports_and_print_accept_computational_cards(self):
        import decisions_report
        import print_view
        cards = ec.build_cards(VERIFICATION, self.sources, (), self.result)
        decisions = {'N1': {'decision': 'retain', 'note': ''}}
        meta = {'job_id': 'abcdef123456', 'filename': 'study.pdf'}
        html = print_view.render(cards, decisions, meta, 'detailed')
        self.assertIn('N1', html)
        for name in dir(decisions_report):
            if name.startswith('render') and callable(getattr(decisions_report, name)):
                try:
                    out = getattr(decisions_report, name)(cards, decisions, meta)
                except TypeError:
                    continue
                self.assertIn('N1', out)


# ---------------------------------------------------------------------------
