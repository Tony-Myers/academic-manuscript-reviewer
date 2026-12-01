"""Numerical preservation between an observation and the finding it is mapped to.

Stage 3A replacement for the exact-token rule ("every number and operator in the
observation must appear in the target"), which rejected valid consolidations
for incidental tokens (table numbers, list numbering, "=", a value written as a
word, a range that summarises the values, arithmetic the model did itself).

What is checked, deterministically and without inference:

* Essential values (reported results, sample sizes, counts) must survive: as the
  same value, the same value at a coarser or finer rounding, a number word, a
  range in the target that contains the value, or (when the target refers to the
  same row/table) the value's presence in the linked manuscript evidence
  supplied with the observation.
* Incidental values are classified, never required: table/figure/section/page
  identifiers, list numbering, citation years, formatting descriptors, values
  inside illustrative or hypothetical clauses ("e.g.", "unless", "if") and the
  model's own arithmetic (approximations, "expected", "would require",
  results of a written calculation). Deterministic statistical records, not the
  model's arithmetic, are the authority for reconstructions.
* Contradictions are detected even when every value is present elsewhere:
  a changed value for the same labelled quantity, a reversed inequality
  against the same threshold, and a conditional reconstruction restated as an
  established error.

A pass means only that no numerical loss or contradiction was detected by
these rules. It never establishes that the consolidation is semantically valid.
"""
from __future__ import annotations

import math
import re
from typing import Dict, Iterable, List, Optional, Sequence, Set

VERSION = 2

MISSING = 'NUMERICAL_DETAILS_NOT_PRESERVED_IN_TARGET'
CHANGED = 'NUMERICAL_VALUE_CHANGED_IN_TARGET'
REVERSED = 'NUMERICAL_RELATION_REVERSED_IN_TARGET'
QUALIFICATION = 'CONDITIONAL_QUALIFICATION_LOST_IN_TARGET'

_NUM = re.compile(r'(?<![\w.])-?(?:\d+(?:\.\d+)?|\.\d+)(?![\w])')
_DASH = '‐‑‒–—−'
_IDENT_RUN = re.compile(
    r'\b(?:tables?|tab\.|figs?\.?|figures?|sections?|chunks?|pages?|pp?\.|equations?|eqs?\.|'
    r'models?|appendix|supplementary\s+(?:table|figure)s?|steps?|stages?|rounds?|items?\s+no\.?)\s*'
    r'((?:[A-Z]?\d+[a-z]?(?:\s*(?:,|and|&|or|to|-)\s*(?=[A-Z]?\d))?\s*)+)', re.I)
_YEAR_CONTEXT = re.compile(r'et al\.?|\(\s*$|,\s*$|[A-Z][a-z]+\s*$')
_FORMAT_AFTER = re.compile(r'^\s*(?:decimal places?|decimals?|digits?|significant figures?|rows?|columns?|'
                           r'chunks?|sections?|pages?|bullets?|headings?)\b', re.I)
_CALC_BEFORE = re.compile(r'(?:≈|~|approximately|approx\.?|about|roughly|around|expected|would\s+(?:require|yield|give|be)|'
                          r'requires?|implied|implies|reconstructed|recalculated|recomputed|computed|calculated|'
                          r'pooled\s+SE|\bSE\b|→|->|gives?|yields?|estimated)\s*(?:[A-Za-z]{1,8}\s*){0,2}[=≈~]?\s*$', re.I)
_ILLUSTRATIVE = re.compile(r'\b(?:e\.g\.|eg\.|i\.e\.)|\b(?:for example|for instance|such as|unless|if|whether)\b', re.I)
_WORDS = {'zero': 0, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8,
          'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12, 'thirteen': 13, 'fourteen': 14, 'fifteen': 15,
          'sixteen': 16, 'seventeen': 17, 'eighteen': 18, 'nineteen': 19, 'twenty': 20, 'thirty': 30,
          'forty': 40, 'fifty': 50, 'hundred': 100}
_GENERIC = {'the', 'a', 'an', 'of', 'in', 'on', 'for', 'and', 'or', 'to', 'is', 'was', 'were', 'are', 'be', 'with',
            'p', 'value', 'values', 'reported', 'report', 'table', 'tables', 'test', 'tests', 'mean', 'means', 'sd',
            'se', 'difference', 'expected', 'two', 'tailed', 'two-tailed', 'group', 'groups', 'this', 'that', 'at',
            'by', 'from', 'than', 'its', 'their', 'gives', 'give', 'would', 'require', 'requires', 'which', 'all',
            'every', 'each', 'none', 'any', 'between', 'range', 'band', 'about', 'approximately', 'roughly', 'n',
            'score', 'scores', 'result', 'results', 'statistic', 'pooled', 'yield', 'yields', 'reconstructed'}
_LOWER, _UPPER = {'<', '<='}, {'>', '>='}
_REL_OP = re.compile(r'(?:\bp\s*|\bP\s*)?(<=|>=|≤|≥|<|>)\s*(-?(?:\d+(?:\.\d+)?|\.\d+))')
_REL_WORD = re.compile(
    r'\b(below|under|less than|lower than|smaller than|above|over|exceed(?:s|ed|ing)?|greater than|higher than|'
    r'larger than|at least|no less than|at most|no more than|significant at(?: the)?|significance at(?: the)?)\s+'
    r'(?:the\s+)?(?:conventional\s+|nominal\s+|declared\s+)?(?:alpha\s+(?:of\s+)?|threshold\s+(?:of\s+)?|level\s+(?:of\s+)?|p\s*=\s*)?'
    r'(-?(?:\d+(?:\.\d+)?|\.\d+))', re.I)
_ALL_SIG = re.compile(r'\b(?:all|every|each)\b[^.;]{0,60}?\b(?:are|were|is|was|reach(?:ed|es)?|achiev(?:ed|es))\s+'
                      r'(?:statistically\s+)?significan(?:t|ce)\b', re.I)
_NONE_SIG = re.compile(r'\b(?:none|no)\b[^.;]{0,60}?\b(?:are|were|is|was|reach(?:ed|es)?|achiev(?:ed|es))\s+'
                       r'(?:statistically\s+)?significan(?:t|ce)\b', re.I)
_NEGATION = re.compile(r'\b(?:no|none|not|never|neither|nor|without|fails?\s+to|failed\s+to|n\'t)\b', re.I)
_CONDITIONAL_OBS = re.compile(
    r'reconstruct|would\s+(?:require|yield|give)|\bexpected\b|\bassum|under\s+(?:a|an|the|standard|independent|'
    r'two)[^.;]{0,50}(?:test|assum)|if\s+(?:it|the\s+test|a\s+\w+\s+test)\s+was|conditional|could\s+reflect|'
    r'possible\s+explanation|suggests?\s+either|appear(?:s)?\s+inconsistent', re.I)
_STAT_TOPIC = re.compile(r'p[\s-]?values?|\bP\b|\btest\b|reconstruct|discrepan|inconsisten|calculat|comput', re.I)
_CERTAIN_ERROR = re.compile(
    r'\b(?:are|is|were|was)\s+(?:simply\s+|clearly\s+|demonstrably\s+)?(?:wrong|incorrect|erroneous|false|invalid|'
    r'miscalculated|fabricated|falsified)\b|\b(?:calculation|computational|arithmetic|reporting)\s+errors?\b|'
    r'\berrors?\s+in\s+the\s+(?:reported|calculation|analysis)\b|\bfabricat|\bfalsif|\bprove[sdn]?\b|'
    r'\bdemonstrat(?:es|ed)\b[^.;]{0,40}\b(?:wrong|incorrect|error)|\bestablished\s+(?:error|mistake)', re.I)
_HEDGE = re.compile(
    r'\b(?:may|might|could|possibl\w*|appear\w*|apparent\w*|suggest\w*|conditional\w*|assum\w*|under|if|unless|'
    r'whether|cannot|warrant\w*|check\w*|clarif\w*|unclear|question\w*|potential\w*|would|not\s+established|'
    r'unstated|unnamed|unknown|provisional|unverified|consistent\s+with)\b', re.I)


def _norm(text: str) -> str:
    text = re.sub(r'(?<!\w)[*_]{1,3}|[*_]{1,3}(?!\w)', '', text or '')
    for ch in _DASH:
        text = text.replace(ch, '-')
    return text.replace(' ', ' ').replace('≤', '<=').replace('≥', '>=')


def _sentences(text: str) -> List[tuple]:
    """(start, end) spans split on sentence ends that are not decimal points."""
    spans, start = [], 0
    for m in re.finditer(r'(?<!\d)[.!?;](?!\d)\s+|\n+', text):
        spans.append((start, m.end())); start = m.end()
    spans.append((start, len(text)))
    return [s for s in spans if text[s[0]:s[1]].strip()]


def _span_of(spans, pos):
    for s in spans:
        if s[0] <= pos < s[1]:
            return s
    return spans[-1] if spans else (0, 0)


def _strip_list_markers(text: str) -> str:
    return re.sub(r'(?m)^(\s*)(?:[-*+]|\d+[.)])\s+', lambda m: m.group(1) + '  ', text)


def _decimals(raw: str) -> int:
    return len(raw.split('.', 1)[1]) if '.' in raw else 0


def _magnitude(raw: str) -> int:
    v = abs(float(raw))
    return -99 if v == 0 else math.floor(math.log10(v))


def _value(raw: str) -> float:
    return float(raw)


def _same(a_raw: str, b_raw: str) -> bool:
    """Equal, or equal at the coarser of the two roundings (>= 2 decimals for fractions)."""
    a, b = _value(a_raw), _value(b_raw)
    if a == b:
        return True
    da, db = _decimals(a_raw), _decimals(b_raw)
    d = min(da, db)
    if d == 0 and (da or db):
        return False
    if abs(a) < 1 and abs(b) < 1 and d < 2:
        return False
    return round(a, d) == round(b, d) and da != db


def _labels(text: str, start: int) -> Set[str]:
    clause_start = max(text.rfind(c, 0, start) for c in (',', ';', '(', ':', '\n', '. '))
    if clause_start > 0 and text[clause_start] == ':':      # "Height: ..." keep the row label
        clause_start = max(text.rfind(c, 0, clause_start) for c in (',', ';', '(', '\n', '. '))
    words = re.findall(r'[A-Za-z][A-Za-z\'\-]{2,}', text[max(0, clause_start):start])[-4:]
    return {w.lower() for w in words if w.lower() not in _GENERIC}


def _illustrative(text: str, start: int, sent) -> bool:
    prefix = text[sent[0]:start]
    open_paren = prefix.rfind('(')
    if open_paren >= 0 and ')' not in prefix[open_paren:] and _ILLUSTRATIVE.search(prefix[open_paren:]):
        return True
    m = None
    for m in _ILLUSTRATIVE.finditer(prefix):
        pass
    return bool(m)


def classify(text: str) -> List[Dict]:
    """Every numerical occurrence with a class: reported, count, identifier, year,
    format, illustrative or model_calculation."""
    text = _strip_list_markers(_norm(text))
    spans = _sentences(text)
    identifiers = set()
    for m in _IDENT_RUN.finditer(text):
        for n in _NUM.finditer(m.group(1)):
            identifiers.add(m.start(1) + n.start())
    out = []
    for m in _NUM.finditer(text):
        raw = m.group(0).lstrip('+')
        start, end = m.start(), m.end()
        sent = _span_of(spans, start)
        before, after = text[max(0, start - 40):start], text[end:end + 30]
        value_class = 'reported'
        if start in identifiers or start + 1 in identifiers:
            value_class = 'identifier'
        elif re.fullmatch(r'(?:19|20)\d\d', raw) and (_YEAR_CONTEXT.search(before) or 'et al' in text[sent[0]:sent[1]]):
            value_class = 'year'
        elif _FORMAT_AFTER.match(after):
            value_class = 'format'
        elif _illustrative(text, start, sent):
            value_class = 'illustrative'
        elif _CALC_BEFORE.search(before) or re.search(r'[-+*/×]\s*\d[\d.]*\s*=\s*$', before):
            value_class = 'model_calculation'
        elif re.match(r'^\s*(?:p|P)?[ -]?values?\b|^\s*(?:comparisons|tests|outcomes|participants|athletes|subjects|'
                      r'patients|studies|items|variables|indicators)\b', after) and '.' not in raw:
            value_class = 'count'
        out.append({'raw': raw, 'value': _value(raw), 'start': start, 'end': end, 'class': value_class,
                    'labels': sorted(_labels(text, start)), 'sentence': [sent[0], sent[1]]})
    return out


def _numbers(text: str) -> List[Dict]:
    text = _norm(text)
    return [{'raw': m.group(0), 'start': m.start()} for m in _NUM.finditer(text)]


def _ranges(text: str) -> List[tuple]:
    text = _norm(text)
    found = []
    for m in re.finditer(r'(-?\d+(?:\.\d+)?)\s*(?:-|to)\s*(-?\d+(?:\.\d+)?)', text):
        found.append((m.group(1), m.group(2)))
    for m in re.finditer(r'between\s+(-?\d+(?:\.\d+)?)\s+and\s+(-?\d+(?:\.\d+)?)', text, re.I):
        found.append((m.group(1), m.group(2)))
    return found


def _words_present(text: str) -> Set[float]:
    found = set()
    for w in re.findall(r'[A-Za-z]+', text or ''):
        if w.lower() in _WORDS:
            found.add(float(_WORDS[w.lower()]))
    return found


def _relations(text: str) -> List[tuple]:
    """(direction, threshold) statements outside quotations and illustrative clauses."""
    text = re.sub(r'["“”][^"“”]{0,240}["“”]', ' ', _norm(text))
    spans = _sentences(text)
    rels = []
    for m in _REL_OP.finditer(text):
        sent = _span_of(spans, m.start())
        if _illustrative(text, m.start(), sent):
            continue
        op = {'≤': '<=', '≥': '>='}.get(m.group(1), m.group(1))
        rels.append((op, float(m.group(2))))
    for m in _REL_WORD.finditer(text):
        sent = _span_of(spans, m.start())
        if _illustrative(text, m.start(), sent):
            continue
        word = m.group(1).lower()
        op = ('<' if word.startswith(('below', 'under', 'less', 'lower', 'smaller', 'significan')) else
              '>=' if word in ('at least', 'no less than') else '<=' if word in ('at most', 'no more than') else '>')
        clause = text[max(sent[0], text.rfind(',', 0, m.start()) + 1):m.start()]
        if _NEGATION.search(clause):
            op = {'<': '>=', '<=': '>', '>': '<=', '>=': '<'}[op]
        rels.append((op, float(m.group(2))))
    for m in _ALL_SIG.finditer(text):
        rels.append(('<', 'alpha'))
    for m in _NONE_SIG.finditer(text):
        rels.append(('>=', 'alpha'))
    return rels


def _side(op):
    return 'lower' if op in _LOWER else 'upper'


def evidence_values(original: str, evidence_texts: Iterable[str]) -> List[str]:
    """Essential observation values that occur verbatim in linked manuscript evidence."""
    pool = ' '.join(_norm(t) for t in evidence_texts if t)
    present = {n['raw'] for n in _numbers(pool)}
    return sorted({c['raw'] for c in classify(original)
                   if c['class'] in ('reported', 'count') and c['raw'] in present})


def check(original: str, target: str, evidence_values_present: Optional[Sequence[str]] = None) -> Dict:
    """Numerical preservation of ``original`` in ``target``. Returns problems and receipts."""
    target_n = _norm(target)
    target_nums = _numbers(target_n)
    target_raw = [n['raw'] for n in target_nums]
    target_words = _words_present(target_n)
    target_ranges = _ranges(target_n)
    tspans = _sentences(target_n)
    evidence = set(evidence_values_present or [])
    classified = classify(original)
    essential, incidental, contradictions, problems = [], [], [], []
    target_lower = target_n.lower()
    for c in classified:
        if c['class'] not in ('reported', 'count'):
            incidental.append({'value': c['raw'], 'class': c['class']})
            continue
        how = None
        if any(_same(c['raw'], t) for t in target_raw):
            how = 'same value' if c['raw'] in target_raw else 'same value at a different rounding'
        elif '.' not in c['raw'] and float(c['raw']) in target_words:
            how = 'number word'
        else:
            for lo, hi in target_ranges:
                a, b = sorted((_value(lo), _value(hi)))
                if a <= c['value'] <= b and (_decimals(lo) > 0) == ('.' in c['raw']):
                    how = f'within target range {lo}-{hi}'; break
        if how is None and c['raw'] in evidence:
            anchors = set(c['labels'])
            table_refs = set(re.findall(r'\btables?\s+(\d+)', _norm(original), re.I))
            if (anchors and any(re.search(r'\b' + re.escape(w) + r'\b', target_lower) for w in anchors)) or \
               (table_refs and any(re.search(r'\btables?\s+(?:\d+\s*(?:,|and|-|to)\s*)*' + t + r'\b', target_n, re.I)
                                   for t in table_refs)):
                how = 'in linked manuscript evidence; target refers to the same row or table'
        essential.append({'value': c['raw'], 'class': c['class'], 'labels': c['labels'],
                          'status': 'preserved' if how else 'missing', 'how': how})
        # Changed value for the same labelled quantity.
        labels = [w for w in c['labels'] if len(w) >= 3]
        if labels:
            for s in tspans:
                sentence = target_lower[s[0]:s[1]]
                if not any(re.search(r'\b' + re.escape(w) + r'\b', sentence) for w in labels):
                    continue
                kin = [t['raw'] for t in target_nums if s[0] <= t['start'] < s[1]
                       and (abs(_value(t['raw'])) < 1) == (abs(c['value']) < 1)
                       and abs(_decimals(t['raw']) - _decimals(c['raw'])) <= 1 and _decimals(c['raw']) >= 2
                       and _magnitude(t['raw']) == _magnitude(c['raw'])
                       and not _CALC_BEFORE.search(target_n[max(0, t['start'] - 40):t['start']])]
                if kin and not any(_same(c['raw'], k) for k in kin) and c['raw'] not in target_raw:
                    contradictions.append({'kind': 'value_changed', 'observation': c['raw'], 'target': kin,
                                           'labels': labels})
                    break
    if any(e['status'] == 'missing' for e in essential):
        problems.append(MISSING)
    if any(x['kind'] == 'value_changed' for x in contradictions):
        problems.append(CHANGED)
    obs_rel, tgt_rel = _relations(original), _relations(target)
    thresholds = {t for _, t in obs_rel}
    for t in thresholds:
        obs_sides = {_side(o) for o, x in obs_rel if x == t or (t == 'alpha' and x == 0.05) or (x == 'alpha' and t == 0.05)}
        tgt_sides = {_side(o) for o, x in tgt_rel if x == t or (t == 'alpha' and x == 0.05) or (x == 'alpha' and t == 0.05)}
        if len(obs_sides) == 1 and tgt_sides and not (obs_sides & tgt_sides):
            contradictions.append({'kind': 'relation_reversed', 'threshold': t,
                                   'observation': sorted(obs_sides), 'target': sorted(tgt_sides)})
    if any(x['kind'] == 'relation_reversed' for x in contradictions):
        problems.append(REVERSED)
    on = _norm(original)
    if _CONDITIONAL_OBS.search(on) and _STAT_TOPIC.search(on):
        for s in tspans:
            sentence = target_n[s[0]:s[1]]
            unquoted = re.sub(r'["“”][^"“”]{0,240}["“”]', ' ', sentence)
            if _STAT_TOPIC.search(unquoted) and _CERTAIN_ERROR.search(unquoted) and not _HEDGE.search(unquoted):
                contradictions.append({'kind': 'conditional_restated_as_error', 'sentence': sentence.strip()[:240]})
                problems.append(QUALIFICATION)
                break
    return {'version': VERSION, 'problems': problems, 'essential': essential, 'incidental': incidental,
            'contradictions': contradictions,
            'authority': 'Deterministic numerical screen only; a pass does not establish semantic preservation.'}
