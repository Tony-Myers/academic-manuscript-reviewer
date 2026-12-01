"""
statistical_consistency.py -- a deterministic check of findings that allege a
contradiction between a reported p-value and a statement about statistical
significance. No model is called and nothing is rewritten.

A finding's allegation is classified, never "corrected":

  no_contradiction       the p-value the finding cites and the significance
                         statement it cites agree under the applicable
                         threshold (declared by the manuscript, or the
                         conventional alpha = .05 when none is declared, which
                         is then said explicitly);
  contradiction_located  they disagree under the declared threshold, AND the
                         manuscript itself states both in one sentence, which
                         establishes that they concern the same comparison;
  different_comparisons  the finding sets values from different time points
                         (for example baseline against post-intervention)
                         against each other; that is not a contradiction;
  source_conflict        the PDF text layer and the Vision transcription read
                         the cited value differently; both readings are kept
                         with their provenance and neither is chosen;
  requires_verification  anything else: the elements needed to establish a
                         contradiction (outcome, comparison, time point,
                         threshold, location of the value) are not all
                         established mechanically.

There is no rule that a p-value above .05 indicates an error. A p-value is
"significant" only relative to a threshold, and an exact p equal to the
threshold is left for verification.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import quote_match as qm

CONVENTIONAL_ALPHA = 0.05
_NUM = r"(0?\.\d+|1(?:\.0+)?)"
_P_VALUE = re.compile(r"(?<![\w.])[pP]\s*(?:-?\s*value)?\s*(<=|>=|=|<|>|≤|≥)\s*" + _NUM)
_P_PAREN = re.compile(r"\b[pP][-\s]?values?\b[^.;()]{0,60}?\(\s*" + _NUM + r"\s*\)")
_ALLEGES = re.compile(r"contradict|inconsisten|not\s+(?:always\s+)?(?:aligned|consistent)|"
                      r"misalign|conflict|discrepan|at\s+odds|does\s+not\s+match", re.I)
_NOT_SIG = re.compile(r"\b(?:no|not|non|without)[-\s]+(?:statistically\s+)?significan\w*|"
                      r"\bdid\s+not\s+(?:differ|reach)\s+(?:statistical\s+)?significan\w*|"
                      r"\bnon-?significan\w*|\binsignifican\w*", re.I)
_SIG = re.compile(r"\b(?:statistically\s+)?significan(?:t|tly|ce)\b", re.I)
_DECLARED = [
    re.compile(r"(?:α|alpha|significance\s+level|level\s+of\s+significance|significance\s+threshold)"
               r"\s*(?:was|of|=|:|is)?\s*(?:set\s+(?:at|to)\s*)?(?:[pPα]\s*[<=≤]\s*)?" + _NUM, re.I),
    re.compile(r"[pP]\s*(?:<|≤|<=)\s*" + _NUM + r"\s*(?:was|were|is)\s+(?:considered|regarded|accepted|deemed|taken\s+as)"
               r"\s*(?:to\s+be\s+|as\s+)?(?:statistically\s+)?significan", re.I),
    re.compile(r"(?:statistical\s+)?significance\s+was\s+(?:set|accepted|defined)\s+(?:at|as)\s*[pP]?\s*(?:<|≤|<=|=)?\s*"
               + _NUM, re.I),
]
_BASELINE = re.compile(r"\b(?:baseline|pre[-\s]?(?:test|intervention|experiment|training)|before\s+(?:the\s+)?"
                       r"(?:experiment|intervention|training))\b", re.I)
_LATER = re.compile(r"\b(?:post[-\s]?(?:test|intervention|experiment|training)|after\s+(?:the\s+)?"
                    r"(?:experiment|intervention|training)|follow[-\s]?up)\b", re.I)
# Sentence ends: a full stop, question or exclamation mark followed by space or a
# line end. A decimal point (".081") never ends a sentence.
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
_QUOTED = re.compile(r"[\"“‘']([^\"”’']{6,})[\"”’']")

LABELS = {
    "no_contradiction": "No contradiction established",
    "contradiction_located": "Contradiction located in the manuscript",
    "different_comparisons": "Different comparisons; not a contradiction by itself",
    "source_conflict": "Unresolved PDF-text / Vision reading of the cited value",
    "requires_verification": "Requires verification",
}


def _value(text: str) -> float:
    return float(text)


def p_values(text: str) -> List[Tuple[str, str]]:
    """(operator, number as written) for every p-value stated in the text."""
    found = [(m.group(1).replace("<=", "≤").replace(">=", "≥"), m.group(2)) for m in _P_VALUE.finditer(text)]
    found += [("=", m.group(1)) for m in _P_PAREN.finditer(text)]
    return list(dict.fromkeys(found))


def declared_thresholds(sources: Dict[str, str]) -> List[float]:
    from statistical_claims import thresholds
    return sorted({r['value'] for r in thresholds(sources) if r['basis'] == 'explicitly_declared'})


def significant(op: str, number: str, alpha: float) -> Optional[bool]:
    """Whether the stated p-value is below alpha; None when the statement
    alone cannot say (an exact p equal to alpha, or a bound that straddles it)."""
    v = _value(number)
    if op == "=":
        return None if v == alpha else v < alpha
    if op in ("<", "≤"):
        return True if v <= alpha and not (op == "≤" and v == alpha) else None
    if op in (">", "≥"):
        return False if v >= alpha else None
    return None


def _claim(text: str) -> Optional[bool]:
    """The significance claim the finding attributes to the manuscript: True
    for a claim of significance, False for a claim of no significance. A quoted
    passage is preferred; otherwise the whole finding."""
    quoted = [q for q in _QUOTED.findall(text) if _SIG.search(q)]
    pool = quoted or [text]
    claims = {False if _NOT_SIG.search(q) else True for q in pool if _SIG.search(q)}
    return claims.pop() if len(claims) == 1 else None


def _readings(number: str, numerical_records: Sequence[dict], finding: str = "") -> List[Dict[str, Any]]:
    """Text/Vision cells in which this value appears in one reading and differs in the other."""
    found = []
    for record in numerical_records or []:
        if record.get("state") != "unresolved_difference":
            continue
        for diff in record.get("differences") or []:
            text_tokens, vision_tokens = diff.get("text_tokens") or [], diff.get("vision_tokens") or []
            from evidence_assessment import conflict_applies
            if (number in text_tokens or number in vision_tokens) and conflict_applies(finding, record, diff):
                found.append({"table": record.get("table"), "page": record.get("physical_page"),
                              "row": diff.get("row"), "text": text_tokens, "vision": vision_tokens,
                              "text_origin": (record.get("text") or {}).get("origin", "PDF text extraction"),
                              "vision_origin": (record.get("vision") or {}).get("origin", "model transcription")})
    return found


def _same_sentence(number: str, claim: bool, sources: Dict[str, str], alpha: Optional[float] = None) -> bool:
    """True when one manuscript sentence states this p-value and a significance
    claim of the stated polarity, with no competing p-value or contrast clause.
    This is a conservative candidate association, not methodological proof."""
    for body in (sources or {}).values():
        if alpha is not None and declared_thresholds({'source': body}) != [alpha]:
            continue
        for sentence in _SENTENCE_END.split(body or ""):
            values = p_values(sentence)
            if len(values) != 1 or values[0][1] != number:
                continue
            # Multiple clauses/endpoints cannot establish comparison identity.
            if re.search(r'(?i)[;]|\b(?:whereas|while|but|and|or|respectively)\b', sentence):
                continue
            if not _SIG.search(sentence):
                continue
            if (not _NOT_SIG.search(sentence)) == claim:
                return True
    return False


def assess(finding: str, sources: Dict[str, str],
           numerical_records: Sequence[dict] = ()) -> Optional[Dict[str, Any]]:
    """Assess a statistical-significance claim without requiring allegation words.
    Wording, comparison identity and threshold uncertainty remain distinct."""
    finding = finding or ""
    from statistical_claims import PRACTICAL
    if PRACTICAL.search(finding) and 'statistically' not in finding.casefold():
        return None
    if not (_ALLEGES.search(finding) or _SIG.search(finding)):
        return None
    ps = p_values(finding)
    if not ps:
        return None
    claim = _claim(finding)
    declared = declared_thresholds(sources)
    from statistical_claims import threshold_context
    result: Dict[str, Any] = {"threshold_context": threshold_context(sources), "p_values": [op + " " + n for op, n in ps], "claim": claim,
                              "declared_thresholds": declared, "readings": []}

    # E: a cited value read differently by the PDF text layer and Vision.
    readings = [dict(r, cited=n) for _, n in ps for r in _readings(n, numerical_records, finding)]
    if readings:
        alpha = declared[0] if len(declared) == 1 else CONVENTIONAL_ALPHA
        for r in readings:
            # The counterpart of the cited value in the other reading, when the
            # two rows align cell for cell; otherwise no comparison is made.
            pair = None
            if len(r["text"]) == len(r["vision"]):
                side, other = (r["text"], r["vision"]) if r["cited"] in r["text"] else (r["vision"], r["text"])
                pair = (side[side.index(r["cited"])], other[side.index(r["cited"])])
            r["conclusions"] = None
            if pair and claim is not None and len(declared) <= 1:
                try:
                    r["conclusions"] = [significant("=", v, alpha) == claim for v in pair]
                except ValueError:
                    r["conclusions"] = None
        result["alpha"] = alpha
        result["alpha_declared"] = len(declared) == 1
        result["readings"] = readings
        result["classification"] = "source_conflict"
        return result

    # C: values from different time points are different comparisons.
    if len(ps) > 1 or (_BASELINE.search(finding) and _LATER.search(finding)):
        if _BASELINE.search(finding) and _LATER.search(finding):
            result["classification"] = "different_comparisons"
            return result
        result["classification"] = "requires_verification"
        result["why"] = "two p-values do not contradict each other unless they concern the same comparison"
        return result

    op, number = ps[0]
    if claim is None:
        result["classification"] = "requires_verification"
        result["why"] = "the significance statement the finding relies on could not be identified"
        return result
    if len(declared) > 1:
        result["classification"] = "requires_verification"
        result["why"] = "the manuscript states more than one significance threshold"
        return result
    alpha = declared[0] if declared else CONVENTIONAL_ALPHA
    result["alpha"] = alpha
    result["alpha_declared"] = bool(declared)
    sig = significant(op, number, alpha)
    if sig is None:
        result["classification"] = "requires_verification"
        result["why"] = "the stated p-value does not fall clearly on one side of the threshold"
        return result
    if not any(float(number) == float(n) for body in (sources or {}).values() for _, n in p_values(body)):
        result['classification'] = 'requires_verification'
        result['why'] = 'the cited value is not located; a conventional threshold is not a reported result'
        return result
    if sig == claim:
        result["classification"] = "no_contradiction"
        return result
    located = any(number == t.text for body in (sources or {}).values() for t in qm.tokens(body))
    if declared and located and _same_sentence(number, claim, sources, alpha):
        result["classification"] = "contradiction_located"
        return result
    result["classification"] = "requires_verification"
    result["why"] = ("the threshold is not declared" if not declared else
                     "the value is not located in the manuscript text" if not located else
                     "the supplied wording does not establish the same outcome, comparison and time point "
                     "for the p-value and significance statement")
    return result


def describe(result: Optional[Dict[str, Any]]) -> str:
    """One sentence for the reader; host wording, never a rewrite of the finding."""
    if not result:
        return ""
    kind = result["classification"]
    p = ", ".join("p " + v for v in result["p_values"])
    claim = {True: "a statement of statistical significance", False: "a statement of no significant difference",
             None: "the significance statement"}[result.get("claim")]
    if kind == "source_conflict":
        parts = []
        for r in result["readings"]:
            parts.append(f"Table {r['table']}, p. {r['page']}, row \"{r['row']}\": {r['text_origin']} reads "
                         f"{' '.join(r['text'])}; {r['vision_origin']} reads {' '.join(r['vision'])}")
        verdicts = [r.get("conclusions") for r in result["readings"]]
        basis = (f"the declared threshold of {result['alpha']:g}" if result.get("alpha_declared") else
                 f"the conventional α = {result['alpha']:g} (no threshold declared)")
        if verdicts and all(v and all(v) for v in verdicts):
            after = (f" Under {basis}, neither reading contradicts {claim}; the readings still differ "
                     "and are not reconciled here.")
        elif verdicts and all(v and not any(v) for v in verdicts):
            after = f" Under {basis}, both readings would contradict {claim}; which value is correct is not established."
        else:
            after = f" Under {basis}, the two readings lead to different conclusions or cannot be compared."
        return (LABELS[kind] + ". " + "; ".join(parts) + "." + after + " Neither reading has been selected; "
                "check the original PDF before relying on the alleged contradiction.")
    if kind == "no_contradiction":
        alpha = result["alpha"]
        basis = (f"the manuscript's declared threshold of {alpha:g}" if result.get("alpha_declared") else
                 f"the conventional α = {alpha:g} (the manuscript does not declare its threshold)")
        return f"{LABELS[kind]}: {p} is consistent with {claim} under {basis}."
    if kind == "contradiction_located":
        return (f"{LABELS[kind]}: one manuscript sentence reports {p} with {claim} that is inconsistent with "
                f"its declared threshold of {result['alpha']:g}. Interpretation still needs human judgement.")
    if kind == "different_comparisons":
        return (f"{LABELS[kind]}: the finding sets values from different time points against each other "
                f"({p}); check whether they concern the same comparison.")
    return f"{LABELS[kind]}: {result.get('why', 'the comparison could not be established')} ({p})."


def assess_items(items: Iterable[Any], sources: Dict[str, str],
                 numerical_records: Sequence[dict] = ()) -> List[Dict[str, Any]]:
    """Checks for every concern or verification prompt that alleges a contradiction."""
    out = []
    for item in items:
        if getattr(item, "kind", None) not in ("concern", "prompt"):
            continue
        result = assess(item.text, sources, numerical_records)
        if result:
            out.append(dict(result, label=item.label, statement=item.text.splitlines()[0][:300]))
    return out
