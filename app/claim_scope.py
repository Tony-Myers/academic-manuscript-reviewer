"""Deterministic claim-scope flags for the existing source verifier (Stage 3A).

Two recurrent methodological errors in appraisals are screened, without any
model call, and passed to the existing verification step as automated flags:

E1  Baseline equivalence: an item that appears to infer equivalence,
    comparability or exchangeability of groups at baseline from non-significant
    difference tests.
E2  Causal language: an item asserting a causal or effectiveness conclusion in
    its own voice, in a review whose observations or appraisal record that
    allocation was non-random, randomisation is not established, or confounding
    is unresolved.

A flag is a pointer for the verifier, never a rejection: the verifier examines
the manuscript and decides. The screens are deliberately conservative:
quotations are removed before matching, and sentences that attribute the claim
to the authors, criticise it, or qualify it are not flagged. A flag therefore
says "check this", and the absence of a flag says nothing about correctness.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List

VERSION = 1

_QUOTED = re.compile(r'["“”][^"“”]{0,400}["“”]|\*[^*\n]{0,400}\*')

_EQUIV_TERM = re.compile(
    r'\b(?:equivalen\w*|comparab\w*|exchangeab\w*|balanced|well[- ]matched|matched groups|'
    r'similar (?:at|before|prior to)\b|no (?:meaningful |important |apparent |relevant |large )?'
    r'(?:pre-?existing |baseline )?differences?)', re.I)
_STRONG_EQUIV = re.compile(r'\b(?:equivalen\w*|exchangeab\w*)', re.I)
_BASELINE = re.compile(
    r'baseline|pre-?(?:experiment\w*|intervention|test|treatment|trial)|before the (?:experiment|intervention|'
    r'trial|training)|demographic|\btable 1\b|at entry|at enrolment|at enrollment', re.I)
_NONSIG = re.compile(
    r'non-?significan\w*|no (?:statistically )?significant (?:difference|imbalance)|not (?:statistically )?significant|'
    r'did not differ (?:statistically |significantly )|\bp\s*(?:=|>|≥)\s*0?\.\d+|p[\s-]?values?', re.I)
_INFER = re.compile(
    r'\b(?:confirm\w*|establish\w*|show\w*|demonstrat\w*|indicat\w*|support\w*|ensur\w*|document\w*|verif\w*|'
    r'prove\w*|suggest\w*|allow\w*|permit\w*|enabl\w*|were|was|are|is)\b', re.I)
_EQUIV_QUALIFIED = re.compile(
    r'does not (?:establish|demonstrate|show|imply|confirm|mean)|do not (?:establish|demonstrate|show|imply|confirm)|'
    r'cannot (?:establish|rule out|confirm|demonstrate|show)|not (?:evidence|proof) of|no formal equivalence|'
    r'equivalence (?:test\w*|margin|analys\w*|bound)|\bTOST\b|two one-sided|only descriptive|descriptive(?:ly)? '
    r'(?:similar|comparison)|is not the same as|not equivalent|is not (?:established|demonstrated)|'
    r'not (?:established|demonstrated)|residual (?:imbalance|confounding)|unmeasured', re.I)

_CAUSAL = re.compile(
    r'\b(?:caus(?:es|ed|ing)\b|causal effect|led to|leads to|resulted in|results in|prevent(?:s|ed)\b|'
    r'reduc(?:es|ed) (?:the )?(?:risk|incidence)|attributable to|due to the (?:intervention|training|programme|program|'
    r'treatment|method)|(?:is|was|were|are) (?:more |highly |clearly )?effective|'
    r'(?:intervention|training|method|programme|program|treatment) (?:improved|increased|reduced|enhanced|prevented|'
    r'produced|caused)|effect of the (?:intervention|training|method|programme|program|treatment) (?:on|was))', re.I)
_CAUSAL_ATTRIBUTED_OR_QUALIFIED = re.compile(
    r'\b(?:claim\w*|assert\w*|states?|stated|describ\w*|report\w*|conclu\w*|according to|the authors?|'
    r'the manuscript|the narrative|the abstract|the text|the paper|framing|language|wording|overstat\w*|'
    r'unsupported|not supported|cannot|can not|does not|do not|did not|not establish\w*|whether|may|might|could|'
    r'would|if|unclear|check\w*|verify|question\w*|interpret\w*|causal (?:inference|interpretation|language|claim)|'
    r'confound\w*|association|associated)\b', re.I)

_DESIGN = {
    'non_random_allocation': re.compile(
        r'non-?random\w*|not random(?:ly)?\b|quasi-?experiment\w*|without random\w*|'
        r'(?:allocat\w*|assign\w*|divid\w*|grouped|split)[^.\n]{0,80}?\b(?:based on|according to|by (?:their )?'
        r'(?:level|preference|choice|ability|clinician|convenience|coach)|self-select\w*)|'
        r'assignment was (?:not random|deterministic)|stratified \(not random\)', re.I),
    'randomisation_not_established': re.compile(
        r'no randomi[sz]ation (?:is |was )?(?:described|reported|stated|mentioned)|'
        r'randomi[sz]ation (?:is |was )?not (?:described|reported|established|stated|mentioned)|'
        r'whether (?:any )?randomi[sz]ation', re.I),
    'confounding_unresolved': re.compile(
        r'(?:residual|potential|unmeasured|possible) confound\w*|confound\w*[^.\n]{0,60}'
        r'(?:cannot be (?:ruled out|excluded)|not (?:addressed|controlled|adjusted|ruled out)|remain\w*)|'
        r'cannot rule out[^.\n]{0,40}(?:confound\w*|imbalance)', re.I),
}


def _sentences(text: str) -> List[str]:
    return [s.strip() for s in re.split(r'(?<=[.!?;])\s+(?=[A-Z(\[])|\n+', text or '') if s.strip()]


def _unquote(text: str) -> str:
    return _QUOTED.sub(' ', text)


def design_signals(observations: Iterable[Dict[str, Any]], report_text: str = '') -> List[Dict[str, Any]]:
    """Recorded design concerns (model-raised observations or appraisal text); not established facts."""
    found = []
    sources = [('observation', o.get('short_id') or o.get('id'), o.get('original') or '') for o in observations or []]
    sources.append(('appraisal', 'report', report_text or ''))
    for kind, rx in _DESIGN.items():
        for origin, ref, text in sources:
            m = rx.search(text)
            if m:
                found.append({'signal': kind, 'origin': origin, 'reference': ref,
                              'excerpt': text[max(0, m.start() - 40):m.end() + 40].replace('\n', ' ').strip()})
                break
    return found


def equivalence_flags(items) -> List[Dict[str, Any]]:
    flags = []
    for item in items:
        if item.kind not in ('strength', 'concern', 'prompt'):
            continue
        text = item.text
        item_has_basis = bool(_BASELINE.search(_unquote(text)))
        for sentence in _sentences(text):
            plain = _unquote(sentence)
            term = _EQUIV_TERM.search(plain)
            if not term or _EQUIV_QUALIFIED.search(plain):
                continue
            baseline = bool(_BASELINE.search(plain)) or item_has_basis
            nonsig = bool(_NONSIG.search(plain)) or bool(_NONSIG.search(_unquote(text)))
            strong = bool(_STRONG_EQUIV.search(plain))
            if baseline and (strong or (nonsig and _INFER.search(plain))):
                flags.append({'kind': 'baseline_equivalence', 'label': item.label, 'excerpt': sentence[:300],
                              'term': term.group(0)})
                break
    return flags


def causal_flags(items, signals: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not signals:
        return []
    flags = []
    for item in items:
        if item.kind not in ('strength', 'concern', 'prompt'):
            continue
        for sentence in _sentences(item.text):
            plain = _unquote(sentence)
            m = _CAUSAL.search(plain)
            if m and not _CAUSAL_ATTRIBUTED_OR_QUALIFIED.search(plain):
                flags.append({'kind': 'causal_language', 'label': item.label, 'excerpt': sentence[:300],
                              'phrase': m.group(0), 'design_signals': sorted({s['signal'] for s in signals})})
                break
    return flags


def message(flag: Dict[str, Any]) -> str:
    if flag['kind'] == 'baseline_equivalence':
        return (f"{flag['label']}: possible inference of baseline equivalence, comparability or exchangeability "
                f"from non-significant difference tests (\"{flag['term']}\"). Check whether the manuscript reports a "
                "formal equivalence analysis (stated margin, for example TOST) or another basis. Distinguish "
                "descriptive similarity, formal equivalence and exchangeability; non-significance is not "
                "equivalence, and baseline balance does not show successful randomisation or absence of confounding. "
                "Keep the item if the manuscript supports it.")
    return (f"{flag['label']}: causal or effectiveness language (\"{flag['phrase']}\") in a review whose observations "
            f"record {', '.join(s.replace('_', ' ') for s in flag['design_signals'])}. Check whether the "
            "manuscript's design supports a causal conclusion; if not, the item should describe an association or "
            "the authors' claim. Keep the item if the manuscript supports it.")


def screen(report_text: str, observations: Iterable[Dict[str, Any]] = ()) -> Dict[str, Any]:
    import source_verification as sv
    items = sv.extract_items(report_text or '')
    signals = design_signals(observations, report_text)
    flags = equivalence_flags(items) + causal_flags(items, signals)
    return {'version': VERSION, 'design_signals': signals, 'flags': flags,
            'messages': [message(f) for f in flags],
            'authority': 'Deterministic pointers for the existing verifier; never a rejection or a finding.'}
