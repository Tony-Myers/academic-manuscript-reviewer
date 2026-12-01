"""Deterministic computational checks of reported quantities (no model calls).

Each check reads a single located statement of the extracted manuscript text,
recomputes what can be recomputed under stated assumptions, and reports a
finding only when the printed values are difficult to reconcile within the
rounding of the printed digits. Anything that cannot be identified reliably is
counted as an abstention, never reported as a warning.

Two evidence classes are produced, kept distinct from model judgements:

  documentary observation        the printed values themselves conflict
                                 (for example interval bounds in reverse order)
  deterministic computational    a recomputation does not reproduce a printed
  finding                        value within rounding, under stated assumptions

A finding is never presented as an author error: extraction loss, typesetting,
a different analysis, adjustment or definition can explain a discrepancy, and
every finding lists the alternatives that apply to it.

Scope (version 1):
  interval_containment   point estimate outside its own reported interval
  reversed_interval      lower bound printed above the upper bound
  test_statistic_p       t, z, r, F, chi-square/H statistic against its p-value
  count_percentage       explicit a/b (x%) and similar arithmetic
  participant_accounting explicitly partitioned groups that should sum to a total
  percentage_change      "from A to B (x%)" where A and B are single values

Not assumed: that every posterior summary lies inside every credible interval;
that group-level percentages reproduce participant-level summaries; that a
reported statistic is an unadjusted, independent-groups, two-sided test.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Dict, List, Optional, Tuple

SCHEMA_VERSION = 1
ORIGIN = "deterministic computational check (application calculation; not an AI judgement)"
CLASS_COMPUTATIONAL = "deterministic computational finding"
CLASS_DOCUMENTARY = "documentary observation"

MINUS = "−‒–—﹣－"
NUM = r"[−\-–]?\s?(?:\d+(?:\.\d+)?|\.\d+)"
PAGE = re.compile(r"\[Page\s+(\d+)\]")
REFERENCES = re.compile(r"\n\s*(?:References|REFERENCES|Reference list|Bibliography)\s*\n")
CITATION = re.compile(r"\bet al\b|\[\d+(?:[,–\-]\s*\d+)*\]|\(\s*[A-Z][A-Za-z\-]+(?:\s+(?:and|&)\s+[A-Z][A-Za-z\-]+)?,?\s+(?:19|20)\d\d[a-z]?\s*\)|(?<=[a-z\)])\d{1,3}(?:[,–\-]\d{1,3})*(?=[\s.,;])")
ADJUSTMENT = re.compile(r"(?i)adjust|correct(?:ed|ion)|bonferroni|holm|tukey|benjamini|hochberg|\bfdr\b|false discovery|[sš]id[aá]k|\bdunn\b|scheff|multiplicity|greenhouse|geisser|huynh|feldt|sphericity")
# p-values from exact or resampling methods need not match the distribution of the printed statistic.
EXACT_METHOD = re.compile(r"(?i)\bexact\b|permutation|bootstrap|resampl|randomi[sz]ation test|monte carlo")
INTERVAL_KIND = r"(?:CI|CrI|CRI|HDI|HPDI?|UI|credible interval|confidence interval|highest (?:posterior )?density interval|uncertainty interval)"
BAYES_KIND = re.compile(r"(?i)CrI|HDI|HPD|credible|posterior|highest")


# ---------------------------------------------------------------------------
# Numbers and rounding
# ---------------------------------------------------------------------------

def _num(raw: str) -> float:
    s = raw.strip().replace(" ", "")
    for ch in MINUS:
        s = s.replace(ch, "-")
    return float(s)


def _decimals(raw: str) -> int:
    s = raw.strip()
    return len(s.split(".")[1]) if "." in s else 0


def _half_unit(raw: str) -> float:
    return 0.5 * 10 ** (-_decimals(raw))


def _compact(raw: str) -> str:
    return re.sub(r"\s", "", raw)


def _fmt(x: float, digits: int = 6) -> str:
    if x == 0:
        return "0"
    if abs(x) < 1e-4:
        return f"{x:.3g}"
    return f"{x:.{digits}g}"


# ---------------------------------------------------------------------------
# Distribution functions (standard library only; checked against SciPy in tests)
# ---------------------------------------------------------------------------

def _betacf(a: float, b: float, x: float) -> float:
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
    h = d
    for m in range(1, 1000):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d; d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1.0 + aa / c; c = c if abs(c) > 1e-300 else 1e-300
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d; d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1.0 + aa / c; c = c if abs(c) > 1e-300 else 1e-300
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            return h
    raise ArithmeticError("incomplete beta did not converge")


def betainc(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1) / (a + b + 2):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1 - x) / b


def gammaincc(a: float, x: float) -> float:
    """Regularised upper incomplete gamma Q(a, x)."""
    if x <= 0:
        return 1.0
    if x < a + 1:
        term = total = 1.0 / a
        ap = a
        for _ in range(10000):
            ap += 1
            term *= x / ap
            total += term
            if abs(term) < abs(total) * 1e-16:
                break
        return 1.0 - total * math.exp(-x + a * math.log(x) - math.lgamma(a))
    b, c, d = x + 1 - a, 1.0 / 1e-300, 1.0 / (x + 1 - a)
    h = d
    for i in range(1, 10000):
        an = -i * (i - a)
        b += 2
        d = an * d + b; d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = b + an / c; c = c if abs(c) > 1e-300 else 1e-300
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-16:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def p_t_two_sided(t: float, df: float) -> float:
    if math.isinf(df):
        return math.erfc(abs(t) / math.sqrt(2))
    return betainc(df / 2.0, 0.5, df / (df + t * t))


def p_z_two_sided(z: float) -> float:
    return math.erfc(abs(z) / math.sqrt(2))


def p_f_upper(f: float, d1: float, d2: float) -> float:
    if f <= 0:
        return 1.0
    return betainc(d2 / 2.0, d1 / 2.0, d2 / (d2 + d1 * f))


def p_chi2_upper(x: float, df: float) -> float:
    return gammaincc(df / 2.0, x / 2.0)


# ---------------------------------------------------------------------------
# Text segmentation (raw spans, so every passage can be located verbatim)
# ---------------------------------------------------------------------------

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z\(\[“\"])|\n\s*\n")


def _statements(text: str):
    """(start, end, statement) spans of the body text, before any reference list."""
    cut = None
    for m in REFERENCES.finditer(text):
        if m.start() > len(text) * 0.4:
            cut = m.start()
    body = text[:cut] if cut else text
    def trimmed(a, b):
        # Leading page markers and whitespace are not part of the statement, so
        # the passage shown on a card can be located verbatim.
        lead = re.match(r"(?:\s*\[Page\s+\d+\]\s*)*\s*", body[a:b])
        a += lead.end() if lead else 0
        while b > a and body[b - 1].isspace():
            b -= 1
        return a, b

    start = 0
    for m in _SENTENCE_END.finditer(body):
        if m.start() > start:
            a, b = trimmed(start, m.start())
            if b > a:
                yield a, b, body[a:b]
        start = m.end()
    if start < len(body):
        a, b = trimmed(start, len(body))
        if b > a:
            yield a, b, body[a:b]


def _page(text: str, offset: int) -> Optional[int]:
    pages = list(PAGE.finditer(text[:offset]))
    return int(pages[-1].group(1)) if pages else None


def _tabular(statement: str) -> bool:
    tokens = statement.split()
    if len(tokens) < 8:
        return False
    numeric = sum(1 for t in tokens if re.fullmatch(r"[−\-–(]?[\d.,%±]+[)\]]?[,;]?", t))
    return numeric / len(tokens) > 0.45 or statement.count("\n") >= 4 and numeric >= 8


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------

def _finding(check: str, evidence_class: str, status: str, source: str, page: Optional[int], statement: str,
             summary: str, reported: List[dict], calculation: dict, assumptions: List[str],
             alternatives: List[str], investigate: str) -> dict:
    key = json.dumps([check, source, re.sub(r"\s+", " ", statement.strip())[:400],
                      [r.get("raw") for r in reported]], ensure_ascii=False)
    return {
        "id": "COMP-" + hashlib.sha256(key.encode()).hexdigest()[:14],
        "check": check,
        "evidence_class": evidence_class,
        "status": status,
        "origin": ORIGIN,
        "summary": summary,
        "location": {"source": source, "page": page, "passage": statement.strip()},
        "reported": reported,
        "calculation": calculation,
        "assumptions": assumptions,
        "limitations_and_alternatives": alternatives,
        "investigate": investigate,
        "author_error_established": False,
        "also_at": [],
    }


COMMON_ALTERNATIVES = [
    "Text extraction from the PDF can lose or alter characters (minus signs, decimal points, superscripts); "
    "check the value in the original PDF before drawing any conclusion.",
    "A typographical or transcription error in the manuscript is possible; so is a statement whose numbers "
    "refer to different quantities than they appear to.",
]


class _Run:
    def __init__(self):
        self.findings: List[dict] = []
        self.consistent: Dict[str, int] = {}
        self.abstained: Dict[str, Dict[str, int]] = {}
        self.examples_consistent: List[dict] = []

    def ok(self, check: str, source: str, page, statement: str, note: str):
        self.consistent[check] = self.consistent.get(check, 0) + 1
        if len(self.examples_consistent) < 40:
            self.examples_consistent.append({"check": check, "source": source, "page": page,
                                             "passage": re.sub(r"\s+", " ", statement.strip())[:300], "note": note})

    def abstain(self, check: str, reason: str):
        self.abstained.setdefault(check, {})
        self.abstained[check][reason] = self.abstained[check].get(reason, 0) + 1

    def add(self, finding: dict):
        for existing in self.findings:
            if (existing["check"] == finding["check"] and
                    [r.get("value") for r in existing["reported"]] == [r.get("value") for r in finding["reported"]]):
                existing["also_at"].append(finding["location"])
                return
        self.findings.append(finding)


# ---------------------------------------------------------------------------
# 1. Intervals: reversed bounds and containment of their own point estimate
# ---------------------------------------------------------------------------

_INTERVAL = re.compile(
    r"(?P<est>" + NUM + r")\s*(?:mm|cm|kg|%|points?|units?)?\s*"
    r"(?:[\(\[]\s*|[,;]\s*)"
    r"(?P<level>\d{2}(?:\.\d+)?)\s*%\s*(?P<kind>" + INTERVAL_KIND + r")\s*[:=,]?\s*[\(\[]?\s*"
    r"(?P<lo>" + NUM + r")\s*(?:mm|cm|kg|%)?\s*(?P<sep>to|,|;|–|—|-)\s*(?P<hi>" + NUM + r")"
    r"\s*(?:mm|cm|kg|%)?\s*[\)\]]?")


def check_intervals(run: _Run, source: str, text: str, start: int, statement: str):
    for m in _INTERVAL.finditer(statement):
        page = _page(text, start + m.start())
        before = statement[max(0, m.start() - 12):m.start()]
        if re.search(r"(?i)\bp\s*[=<>]\s*$|\bn\s*=\s*$|\bN\s*=\s*$", before):
            run.abstain("interval", "number before the interval is not an estimate")
            continue
        raw = {k: m.group(k) for k in ("est", "lo", "hi")}
        if m.group("sep") in ("-", "–") and raw["hi"].strip()[:1] in "-−–":
            run.abstain("interval", "ambiguous dash between bounds")
            continue
        est, lo, hi = (_num(raw[k]) for k in ("est", "lo", "hi"))
        tol = max(_half_unit(raw[k]) for k in raw) + 1e-12
        bayes = bool(BAYES_KIND.search(m.group("kind")))
        kind = m.group("kind")
        guaranteed, basis = _containment_basis(kind, statement[max(0, m.start() - 80):m.start()], statement)
        reported = [{"name": "point estimate", "raw": raw["est"].strip(), "value": est},
                    {"name": f"{m.group('level')}% {kind} lower bound (as printed first)", "raw": raw["lo"].strip(), "value": lo},
                    {"name": f"{m.group('level')}% {kind} upper bound (as printed second)", "raw": raw["hi"].strip(), "value": hi}]
        matched = m.group(0).strip()
        if lo > hi + tol:
            sign_hint = []
            if -lo <= hi and -lo - tol <= est <= hi + tol:
                sign_hint.append(f"If the first bound were {_fmt(-lo)} (a lost minus sign), the interval would be "
                                 f"[{_fmt(-lo)}, {_fmt(hi)}] and would contain the estimate {_fmt(est)}.")
            outside = not (min(lo, hi) - tol <= est <= max(lo, hi) + tol)
            run.add(_finding(
                "reversed_interval", CLASS_DOCUMENTARY, "printed values in conflict", source, page, statement,
                f"The printed {kind} '{raw['lo'].strip()} to {raw['hi'].strip()}' lists a lower bound above the upper bound"
                + (f", and the estimate {raw['est'].strip()} lies outside both orderings." if outside else "."),
                reported,
                {"method": "ordering of printed bounds", "steps": [
                    f"lower bound as printed = {_fmt(lo)}", f"upper bound as printed = {_fmt(hi)}",
                    f"{_fmt(lo)} > {_fmt(hi)} beyond rounding tolerance {_fmt(tol)}",
                    f"estimate {_fmt(est)} within [{_fmt(min(lo, hi))}, {_fmt(max(lo, hi))}]: {not outside}"],
                 "matched_text": matched},
                ["The two numbers are the lower and upper bounds of one interval for the adjacent estimate."],
                sign_hint + COMMON_ALTERNATIVES + [
                    "Some reports deliberately list bounds as (upper, lower) or report a transformed scale; "
                    "check the table or Methods for the convention used."],
                "Check the interval in the original PDF and ask the authors to confirm the correct bounds "
                "(including any missing minus signs) and which estimate the interval belongs to."))
            continue
        if est < lo - tol or est > hi + tol:
            alternatives = list(COMMON_ALTERNATIVES)
            if -lo <= hi and -lo - tol <= est <= hi + tol:
                alternatives.insert(0, f"If the lower bound were {_fmt(-lo)} (a lost minus sign) the interval would contain the estimate.")
            if bayes:
                alternatives.append(
                    "For a posterior distribution, a mean or mode can lie outside a highest-density or equal-tailed "
                    "interval when the posterior is strongly skewed or multimodal; a posterior median lies inside an "
                    "equal-tailed interval. Check which posterior summary and interval type were reported.")
            alternatives.append("The interval may belong to a different quantity, scale (for example log versus "
                                "ratio scale) or model than the adjacent estimate.")
            if not guaranteed:
                alternatives.insert(0, "Containment is not guaranteed here: " + basis)
            run.add(_finding(
                "interval_containment", CLASS_COMPUTATIONAL,
                "conditional discrepancy" if guaranteed else
                "conditional observation (containment usual but not guaranteed for this summary)",
                source, page, statement,
                f"The estimate {raw['est'].strip()} lies outside its reported {m.group('level')}% {kind} "
                f"[{raw['lo'].strip()}, {raw['hi'].strip()}], beyond the rounding of the printed digits"
                + ("." if guaranteed else "; for this summary and interval, containment is usual but not guaranteed."),
                reported,
                {"method": "containment of the estimate within its own interval, allowing half a unit in the last printed digit",
                 "steps": [f"interval = [{_fmt(lo)}, {_fmt(hi)}]", f"rounding tolerance = {_fmt(tol)}",
                           f"estimate = {_fmt(est)}",
                           f"distance outside = {_fmt(lo - est if est < lo else est - hi)}"],
                 "matched_text": matched},
                ["The interval is reported for the adjacent estimate, on the same scale.",
                 ("Containment is expected: " if guaranteed else "Containment is not assumed: ") + basis],
                alternatives,
                "Check the estimate and interval in the original PDF; ask the authors to confirm both values, which "
                "summary and interval type were reported, and whether a sign or digit was lost."))
        else:
            run.ok("interval_containment", source, page, statement,
                   f"estimate {raw['est'].strip()} within {m.group('level')}% {kind} [{raw['lo'].strip()}, {raw['hi'].strip()}]")


def _containment_basis(kind: str, before: str, statement: str) -> Tuple[bool, str]:
    """Whether the estimate must lie inside this interval, and why.

    Guaranteed only where it follows from the definitions: a posterior median
    inside an equal-tailed credible interval; a posterior mode inside a
    highest-density interval of a unimodal posterior; a conventional
    (non-bootstrap) confidence interval around its own estimate. A posterior
    mean, an unnamed posterior summary or a bootstrap percentile interval can
    legitimately lie outside."""
    words = before.lower()
    hdi = bool(re.search(r"(?i)HDI|HPD|highest", kind))
    summary = ("median" if re.search(r"\bmedian", words) else "mode" if re.search(r"\bmode\b|\bmap\b|maximum a posteriori", words)
               else "mean" if re.search(r"\bmean\b|\baverage", words) else None)
    if re.search(r"(?i)bootstrap", statement):
        return False, ("a bootstrap (for example percentile) interval need not contain the sample estimate when the "
                       "bootstrap distribution is biased or skewed.")
    if not BAYES_KIND.search(kind):
        return True, "a conventional confidence interval is constructed around its own point estimate."
    if summary == "median" and not hdi:
        return True, "a posterior median lies inside any equal-tailed credible interval by definition."
    if summary == "mode" and hdi:
        return True, "a posterior mode lies inside a highest-density interval when the posterior is unimodal."
    named = {"mean": "a posterior mean", "median": "a posterior median with a highest-density interval",
             "mode": "a posterior mode with an equal-tailed interval", None: "an unnamed posterior summary"}[summary]
    return False, (f"{named} can lie outside its credible interval when the posterior is skewed or multimodal, "
                   "although a large distance outside is unusual.")


# ---------------------------------------------------------------------------
# 2. Test statistics against their p-values
# ---------------------------------------------------------------------------

_P = r"\bp\s*(?P<op>[=<>≤≥]|&lt;|&gt;)\s*(?P<p>0?\.\d+|1(?:\.0+)?|\d\.\d+[eE][\-−]\d+)"
_STATS = [
    ("t", re.compile(r"(?<![A-Za-z])t\s*\(\s*(?P<d1>\d+(?:\.\d+)?)\s*\)\s*=\s*(?P<s>" + NUM + ")")),
    ("t_nodf", re.compile(r"(?<![A-Za-z])t\s*=\s*(?P<s>" + NUM + ")")),
    ("r", re.compile(r"(?<![A-Za-z])r\s*\(\s*(?P<d1>\d+)\s*\)\s*=\s*(?P<s>" + NUM + ")")),
    ("F", re.compile(r"(?<![A-Za-z])F\s*\(\s*(?P<d1>\d+(?:\.\d+)?)\s*,\s*(?P<d2>\d+(?:\.\d+)?)\s*\)\s*=\s*(?P<s>" + NUM + ")")),
    ("chi2", re.compile(r"(?:χ\s*2|χ²|χ\^2|[Cc]hi[- ]?squared?|X2|\bH)\s*\(\s*(?P<d1>\d+)\s*(?:,\s*[Nn]\s*=\s*\d+\s*)?\)\s*=\s*(?P<s>" + NUM + ")")),
    ("z", re.compile(r"(?<![A-Za-z])[zZ]\s*=\s*(?P<s>" + NUM + ")")),
]


def _p_of(kind: str, s: float, d1: Optional[float], d2: Optional[float]) -> float:
    if kind == "t":
        return p_t_two_sided(s, d1)
    if kind == "r":
        if abs(s) >= 1:
            return 0.0
        return p_t_two_sided(s * math.sqrt(d1 / (1 - s * s)), d1)
    if kind == "F":
        return p_f_upper(s, d1, d2)
    if kind == "chi2":
        return p_chi2_upper(s, d1)
    if kind == "z":
        return p_z_two_sided(s)
    raise ValueError(kind)


def _p_range(kind: str, raw_s: str, d1, d2) -> Tuple[float, float]:
    s, h = abs(_num(raw_s)), _half_unit(raw_s)
    if kind == "t_nodf":   # bound over every df >= 1: p is largest at df = 1 and smallest as df -> infinity
        lo_s, hi_s = max(0.0, s - h), s + h
        return p_t_two_sided(hi_s, math.inf), p_t_two_sided(lo_s, 1.0)
    lo_s, hi_s = max(0.0, s - h), s + h
    if kind == "r":
        hi_s = min(hi_s, 0.999999999)
    values = [_p_of(kind, x, a, b) for x in (lo_s, hi_s) for a in _df_options(kind, d1) for b in _df_options(kind, d2, True)]
    return min(values), max(values)


def _df_options(kind: str, df, denominator: bool = False):
    """Printed df, widened by half a unit when a t or F df is printed as a whole
    number: Welch, Satterthwaite and sphericity-corrected df are often rounded."""
    if df is None:
        return [None]
    if kind in ("t", "F") and float(df).is_integer():
        return [max(df - 0.5, 0.5), df, df + 0.5]
    return [df]


def _reported_p(op: str, raw: str) -> Tuple[str, float, float]:
    op = {"&lt;": "<", "&gt;": ">", "≤": "<", "≥": ">"}.get(op, op)
    value = _num(raw)
    if op == "=" and value == 0:
        return "<", 5 * 10 ** (-(_decimals(raw) + 1)), 0.0
    return op, value, (_half_unit(raw) if op == "=" else 0.0)


def _p_consistent(op: str, value: float, tol: float, pmin: float, pmax: float) -> bool:
    if op == "=":
        return pmin - tol - 1e-12 <= value <= pmax + tol + 1e-12
    if op == "<":
        return pmin < value + 1e-12
    if op == ">":
        return pmax > value - 1e-12
    return True


STAT_NAMES = {"t": "t", "t_nodf": "t (degrees of freedom not stated)", "r": "Pearson r", "F": "F",
              "chi2": "chi-square (or H, chi-square approximation)", "z": "z (normal approximation)"}


def check_test_statistics(run: _Run, source: str, text: str, start: int, statement: str, context: str):
    hits = []
    for kind, rx in _STATS:
        for m in rx.finditer(statement):
            if any(m.start() < e and s < m.end() for s, e, _k, _m in hits):
                continue
            hits.append((m.start(), m.end(), kind, m))
    hits.sort()
    for i, (s0, e0, kind, m) in enumerate(hits):
        stop = hits[i + 1][0] if i + 1 < len(hits) else len(statement)
        window = statement[e0:stop]
        ps = list(re.finditer(_P, window, re.I))
        page = _page(text, start + s0)
        if len(ps) != 1:
            run.abstain("test_statistic", "no single p-value bound to the statistic")
            continue
        pm = ps[0]
        if re.search(r"(?i)one[- ]?(?:sided|tailed)", context):
            run.abstain("test_statistic", "one-sided test mentioned")
            continue
        d1 = float(m.group("d1")) if "d1" in m.groupdict() and m.group("d1") else None
        d2 = float(m.group("d2")) if "d2" in m.groupdict() and m.group("d2") else None
        if kind in ("t", "r", "F", "chi2") and (d1 is None or d1 <= 0 or (kind == "F" and not d2)):
            run.abstain("test_statistic", "degrees of freedom invalid")
            continue
        raw_s = m.group("s")
        pmin, pmax = _p_range(kind, raw_s, d1, d2)
        op, value, ptol = _reported_p(pm.group("op"), pm.group("p"))
        matched = statement[s0:e0 + pm.end()].strip()
        if _p_consistent(op, value, ptol, pmin, pmax):
            run.ok("test_statistic_p", source, page, statement,
                   f"{STAT_NAMES[kind]} {_compact(raw_s)} gives p in [{_fmt(pmin, 4)}, {_fmt(pmax, 4)}]"
                   + (" over all df ≥ 1 (compatible for some df; not confirmed)" if kind == "t_nodf" else "")
                   + f"; reported p {op} {pm.group('p')}")
            continue
        two_sided = kind in ("t", "t_nodf", "r", "z")
        if two_sided and _p_consistent(op, value, ptol, pmin / 2, pmax / 2):
            run.abstain("test_statistic", "consistent with a one-sided test")
            continue
        adjusted_possible = bool(ADJUSTMENT.search(context))
        if adjusted_possible and value > pmax:
            run.abstain("test_statistic", "reported p may be adjusted for multiplicity")
            continue
        if EXACT_METHOD.search(context):
            run.abstain("test_statistic", "an exact or resampling method is mentioned; its p need not follow the statistic's distribution")
            continue
        if kind == "t_nodf" and value < pmin:
            run.abstain("test_statistic", "df not stated and reported p is below the df-free bound")
            continue
        direction = "larger" if value > pmax else "smaller"
        assumptions = {
            "t": ["The statistic is a t statistic with the stated degrees of freedom (a whole-number df is "
                  "widened by ±0.5 to allow for rounded Welch or Satterthwaite df)."],
            "t_nodf": ["The statistic is a t statistic; the degrees of freedom are not stated, so the p-value is "
                       "bounded over every possible value (df from 1 to infinity).",
                       ],
            "r": ["The coefficient is a Pearson correlation tested with the stated degrees of freedom (t = r√(df/(1−r²)))."],
            "F": ["The statistic is an F statistic with the stated numerator and denominator degrees of freedom "
                  "(whole-number df widened by ±0.5 for rounding); the p-value is its upper tail."],
            "chi2": ["The statistic is referred to a chi-square distribution with the stated degrees of freedom "
                     "(Kruskal–Wallis H uses this approximation); the p-value is its upper tail."],
            "z": ["The statistic is referred to the standard normal distribution (an asymptotic p-value)."],
        }[kind] + (["Sidedness: the reported p is incompatible with both the two-sided and the one-sided p-value "
                    "of this statistic (one-sided compatibility is never reported)."] if two_sided else []) + [
            "The p-value printed after the statistic belongs to this statistic, is unadjusted (adjustment can only "
            "increase a p-value) and comes from the stated distribution rather than an exact or resampling method "
            "(statements mentioning such methods are not checked)."]
        alternatives = COMMON_ALTERNATIVES + [
            "The p-value may come from a different test, an exact or permutation method, a corrected or adjusted "
            "procedure, or a different degrees-of-freedom approximation than the printed statistic.",
            "The statistic or p-value may belong to a different comparison in the same sentence."]
        if adjusted_possible:
            alternatives.append("Multiplicity adjustment is mentioned nearby; an adjusted p-value cannot be "
                                "smaller than the unadjusted one, so adjustment does not explain this discrepancy.")
        run.add(_finding(
            "test_statistic_p", CLASS_COMPUTATIONAL, "conditional discrepancy", source, page, statement,
            f"The reported p {op} {pm.group('p')} is {direction} than the p-value implied by "
            f"{STAT_NAMES[kind]} = {_compact(raw_s)}"
            + (f" with {int(d1) if d1 and d1.is_integer() else d1} df" if kind in ("t", "r", "chi2") else "")
            + (f" with ({_fmt(d1)}, {_fmt(d2)}) df" if kind == "F" else "")
            + f" (implied range {_fmt(pmin, 4)} to {_fmt(pmax, 4)}, allowing for rounding of the statistic).",
            [{"name": STAT_NAMES[kind], "raw": _compact(raw_s), "value": _num(raw_s)}]
            + ([{"name": "degrees of freedom", "raw": m.group("d1"), "value": d1}] if d1 else [])
            + ([{"name": "denominator degrees of freedom", "raw": m.group("d2"), "value": d2}] if d2 else [])
            + [{"name": "reported p-value", "raw": f"{op} {pm.group('p')}", "value": value}],
            {"method": ("two-sided " if two_sided else "upper-tail ") + "p-value of the printed statistic; "
                       "the statistic is varied by half a unit in its last printed digit",
             "steps": [f"statistic = {_compact(raw_s)} ± {_fmt(_half_unit(raw_s))}",
                       f"implied p from {_fmt(pmin, 6)} to {_fmt(pmax, 6)}"
                       + (" (over all df ≥ 1)" if kind == "t_nodf" else ""),
                       f"reported p {op} {pm.group('p')} (rounding tolerance {_fmt(ptol)})"]
                      + ([f"one-sided range {_fmt(pmin / 2, 6)} to {_fmt(pmax / 2, 6)} also excludes the reported p"]
                         if two_sided else [])
                      + (["whole-number df widened by ±0.5"] if kind in ("t", "F") else []),
             "matched_text": matched,
             "distribution": {"t": "Student t", "t_nodf": "Student t, all df", "r": "Student t via r",
                              "F": "F", "chi2": "chi-square", "z": "standard normal"}[kind]},
            assumptions, alternatives,
            "Ask which test produced the reported p-value, whether it was adjusted, its sidedness and degrees of "
            "freedom, and confirm the printed statistic and p-value against the original output."))


# ---------------------------------------------------------------------------
# 3. Counts and percentages with an explicit denominator
# ---------------------------------------------------------------------------

_INT = r"\d{1,6}"
_PCT_FORMS = [
    re.compile(r"(?<![\d.])(?P<a>" + _INT + r")\s*/\s*(?P<b>" + _INT + r")\s*\(\s*(?P<pct>\d{1,3}(?:\.\d+)?)\s*%\s*\)"),
    re.compile(r"(?<![\d.])(?P<a>" + _INT + r")\s+(?:of|out of)\s+(?:the\s+|all\s+)?(?P<b>" + _INT + r")\b[^()%]{0,40}?\(\s*(?P<pct>\d{1,3}(?:\.\d+)?)\s*%\s*\)"),
    re.compile(r"(?<![\d.])(?P<pct>\d{1,3}(?:\.\d+)?)\s*%\s*\(\s*(?:n\s*=\s*)?(?P<a>" + _INT + r")\s*(?:/|of|out of)\s*(?P<b>" + _INT + r")\s*\)"),
]


def check_percentages(run: _Run, source: str, text: str, start: int, statement: str):
    seen = set()
    for rx in _PCT_FORMS:
        for m in rx.finditer(statement):
            if m.span() in seen:
                continue
            seen.add(m.span())
            a, b, raw_pct = int(m.group("a")), int(m.group("b")), m.group("pct")
            page = _page(text, start + m.start())
            if b == 0 or a > b:
                run.abstain("percentage", "numerator larger than denominator or zero denominator")
                continue
            pct, tol = float(raw_pct), _half_unit(raw_pct) + 1e-9
            exact = 100.0 * a / b
            if abs(exact - pct) <= tol or abs(math.floor(exact * 10 ** _decimals(raw_pct)) / 10 ** _decimals(raw_pct) - pct) <= 1e-9:
                run.ok("count_percentage", source, page, statement, f"{a}/{b} = {exact:.4f}% (reported {raw_pct}%)")
                continue
            implied = [n for n in range(max(1, a), max(a, 1) * 1000 + 1) if abs(100.0 * a / n - pct) <= tol][:5]
            run.add(_finding(
                "count_percentage", CLASS_COMPUTATIONAL, "conditional discrepancy", source, page, statement,
                f"{a}/{b} = {exact:.2f}%, but the printed percentage is {raw_pct}%.",
                [{"name": "count", "raw": m.group("a"), "value": a}, {"name": "denominator", "raw": m.group("b"), "value": b},
                 {"name": "reported percentage", "raw": raw_pct + "%", "value": pct}],
                {"method": "100 × count / denominator, compared within half a unit of the last printed digit",
                 "steps": [f"100 × {a} / {b} = {exact:.6f}", f"reported {raw_pct}% (tolerance ±{_fmt(tol)})",
                           "denominators that would reproduce the printed percentage with this count: "
                           + (", ".join(map(str, implied)) if implied else "none up to 1000 × count")],
                 "matched_text": m.group(0)},
                ["The printed count and denominator are the numerator and denominator of the printed percentage."],
                COMMON_ALTERNATIVES + ["The percentage may use a different denominator (for example participants with "
                                       "complete data) than the count printed beside it."],
                "Ask the authors to confirm the count, the denominator used for the percentage, and the percentage."))


# ---------------------------------------------------------------------------
# 4. Participant accounting (explicitly partitioned groups)
# ---------------------------------------------------------------------------

_POP = r"(?:participants|patients|subjects|athletes|players|adults|adolescents|children|individuals|volunteers|students|respondents|people|persons|men and women)"
_SEX = re.compile(r"(?P<total>" + _INT + r")\s+(?:[\w\-]+\s+){0,4}?" + _POP + r"\b[^.;()]{0,60}?\(\s*"
                  r"(?:n\s*=\s*)?(?P<a>" + _INT + r")\s+(?P<la>men|males|boys|women|females|girls)\s*(?:,|and|;)\s*"
                  r"(?:n\s*=\s*)?(?P<b>" + _INT + r")\s+(?P<lb>men|males|boys|women|females|girls)\s*\)")
_ALLOC = re.compile(r"(?i)\b(?:randomi[sz]ed|allocated|assigned|divided)\b")
_TOTAL = re.compile(r"(?:\b[Nn]\s*=\s*(?P<n>" + _INT + r")\b|(?P<w>" + _INT + r")\s+(?:[\w\-]+\s+){0,3}?" + _POP + r"\s+(?:were|was)\s+(?:randomi[sz]ed|allocated|assigned|divided))")
_GROUP_N = re.compile(r"\(\s*n\s*=\s*(?P<g>" + _INT + r")\s*\)")


def check_accounting(run: _Run, source: str, text: str, start: int, statement: str):
    for m in _SEX.finditer(statement):
        la, lb = m.group("la").lower(), m.group("lb").lower()
        male = {"men", "males", "boys"}
        if (la in male) == (lb in male):
            run.abstain("accounting", "groups not a complementary pair")
            continue
        total, a, b = int(m.group("total")), int(m.group("a")), int(m.group("b"))
        page = _page(text, start + m.start())
        if a + b == total:
            run.ok("participant_accounting", source, page, statement, f"{a} + {b} = {total}")
            continue
        run.add(_finding(
            "participant_accounting", CLASS_COMPUTATIONAL, "conditional discrepancy", source, page, statement,
            f"The listed groups ({a} {la}, {b} {lb}) sum to {a + b}, not the stated total of {total}.",
            [{"name": "stated total", "raw": m.group("total"), "value": total},
             {"name": la, "raw": m.group("a"), "value": a}, {"name": lb, "raw": m.group("b"), "value": b}],
            {"method": "sum of explicitly listed groups against the stated total",
             "steps": [f"{a} + {b} = {a + b}", f"stated total = {total}", f"difference = {total - (a + b)}"],
             "matched_text": m.group(0)},
            ["The two listed groups are mutually exclusive and together make up the stated total."],
            COMMON_ALTERNATIVES + ["Other or unreported categories, or participants with missing data, may "
                                   "account for the difference."],
            "Ask the authors to reconcile the group counts with the stated total and report any other or missing category."))
    if _ALLOC.search(statement):
        group_spans = [g.span() for g in _GROUP_N.finditer(statement)]
        groups = [int(g.group("g")) for g in _GROUP_N.finditer(statement)]
        totals = [t for t in _TOTAL.finditer(statement)
                  if not any(gs <= t.start() < ge for gs, ge in group_spans)]
        page = _page(text, start)
        if len(totals) != 1 or len(groups) < 2:
            if groups:
                run.abstain("accounting", "allocation sentence without a single total and two or more group counts")
            return
        t = totals[0]
        total = int(t.group("n") or t.group("w"))
        if total in groups:
            run.abstain("accounting", "total ambiguous with a group count")
            return
        if sum(groups) == total:
            run.ok("participant_accounting", source, page, statement, f"{' + '.join(map(str, groups))} = {total}")
            return
        run.add(_finding(
            "participant_accounting", CLASS_COMPUTATIONAL, "conditional discrepancy", source, page, statement,
            f"The allocated group sizes ({', '.join(map(str, groups))}) sum to {sum(groups)}, not the stated total of {total}.",
            [{"name": "stated total", "raw": str(total), "value": total}]
            + [{"name": f"group {i + 1}", "raw": str(g), "value": g} for i, g in enumerate(groups)],
            {"method": "sum of allocated groups in one sentence against the single stated total",
             "steps": [f"{' + '.join(map(str, groups))} = {sum(groups)}", f"stated total = {total}"],
             "matched_text": statement.strip()[:300]},
            ["The sentence describes one allocation of the stated total into the listed, mutually exclusive groups."],
            COMMON_ALTERNATIVES + ["The total may refer to a different stage (screened, enrolled, analysed) from "
                                   "the allocated group sizes."],
            "Ask the authors for a participant-flow account that reconciles the total with each group."))


# ---------------------------------------------------------------------------
# 5. Percentage change between two single values
# ---------------------------------------------------------------------------

_CHANGE = re.compile(r"(?i)(?P<verb>increas\w*|decreas\w*|reduc\w*|ris\w*|fell|drop\w*|declin\w*|improv\w*|chang\w*|went)\s+"
                     r"from\s+(?P<a>" + NUM + r")\s*(?P<ua>[a-z%]{0,6})\s+to\s+(?P<b>" + NUM + r")\s*(?P<ub>[a-z%]{0,6})"
                     r"\s*(?:\(\s*|,\s*(?:an?|or)\s+|;\s*)(?P<sign>[+\-−])?\s*(?P<pct>\d{1,4}(?:\.\d+)?)\s*%")


def check_percentage_change(run: _Run, source: str, text: str, start: int, statement: str):
    for m in _CHANGE.finditer(statement):
        page = _page(text, start + m.start())
        seg = statement[max(0, m.start() - 40):m.end() + 5]
        if "±" in statement[m.start():m.end() + 10] or re.search(r"(?i)\b(?:mean|median|average|averaged)\b", seg):
            run.abstain("percentage_change", "group summaries: participant-level changes need not reproduce them")
            continue
        if m.group("ua") and m.group("ub") and m.group("ua").lower() != m.group("ub").lower():
            run.abstain("percentage_change", "different units")
            continue
        if "%" in (m.group("ua") or "") or "%" in (m.group("ub") or ""):
            run.abstain("percentage_change", "values are percentages (points versus relative change ambiguous)")
            continue
        ra, rb, rp = m.group("a"), m.group("b"), m.group("pct")
        a, b, pct = _num(ra), _num(rb), float(rp)
        if a <= 0:
            run.abstain("percentage_change", "non-positive baseline")
            continue
        corners = [(b + sb * _half_unit(rb) - (a + sa * _half_unit(ra))) / (a + sa * _half_unit(ra)) * 100
                   for sa in (-1, 1) for sb in (-1, 1)]
        lo, hi = min(corners), max(corners)
        tol = _half_unit(rp)
        magnitude_ok = min(abs(lo), abs(hi)) - tol <= pct <= max(abs(lo), abs(hi)) + tol or (lo <= 0 <= hi and pct <= max(abs(lo), abs(hi)) + tol)
        verb = m.group("verb").lower()
        stated_down = verb.startswith(("decreas", "reduc", "fell", "drop", "declin")) or m.group("sign") in ("-", "−")
        actual_down = b < a
        direction_ok = not (verb.startswith(("increas", "ris", "decreas", "reduc", "fell", "drop", "declin")) or m.group("sign")) \
            or stated_down == actual_down
        exact = (b - a) / a * 100
        if magnitude_ok and direction_ok:
            run.ok("percentage_change", source, page, statement, f"({_fmt(b)} − {_fmt(a)}) / {_fmt(a)} = {exact:.2f}% (reported {rp}%)")
            continue
        run.add(_finding(
            "percentage_change", CLASS_COMPUTATIONAL, "conditional discrepancy", source, page, statement,
            f"A change from {ra.strip()} to {rb.strip()} is {exact:+.2f}%, but the printed change is "
            f"{(m.group('sign') or '')}{rp}%" + ("" if direction_ok else " (direction also differs)") + ".",
            [{"name": "starting value", "raw": ra.strip(), "value": a}, {"name": "final value", "raw": rb.strip(), "value": b},
             {"name": "reported percentage change", "raw": (m.group("sign") or "") + rp + "%", "value": pct}],
            {"method": "relative change (final − start) / start × 100, with both values varied by half a unit in their last digit",
             "steps": [f"({_fmt(b)} − {_fmt(a)}) / {_fmt(a)} × 100 = {exact:.4f}%",
                       f"range allowing for rounding: {lo:.4f}% to {hi:.4f}%", f"reported {rp}% (tolerance ±{_fmt(tol)})"],
             "matched_text": m.group(0)},
            ["The two values are single quantities (not group means of individual changes), and the percentage is "
             "the relative change between them."],
            COMMON_ALTERNATIVES + ["The percentage may be a change in percentage points, or computed from unrounded "
                                   "or individual-level values."],
            "Ask the authors how the percentage change was defined and computed."))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run_checks(sources: Dict[str, str]) -> dict:
    """All checks over every source. No model calls, file writes or network access."""
    run = _Run()
    for source, text in (sources or {}).items():
        if not isinstance(text, str) or not text.strip():
            continue
        previous = ""
        for start, end, statement in _statements(text):
            if not re.search(r"\d", statement):
                previous = statement
                continue
            if _tabular(statement):
                run.abstain("all", "tabular text (table alignment cannot be established from the text layer)")
                previous = statement
                continue
            if CITATION.search(statement):
                run.abstain("all", "statement cites other work (numbers may belong to a cited study)")
                previous = statement
                continue
            context = previous + " " + statement
            check_intervals(run, source, text, start, statement)
            check_test_statistics(run, source, text, start, statement, context)
            check_percentages(run, source, text, start, statement)
            check_accounting(run, source, text, start, statement)
            check_percentage_change(run, source, text, start, statement)
            previous = statement
    return {
        "schema_version": SCHEMA_VERSION,
        "origin": ORIGIN,
        "checks": ["reversed_interval", "interval_containment", "test_statistic_p", "count_percentage",
                   "participant_accounting", "percentage_change"],
        "findings": run.findings,
        "consistent_counts": run.consistent,
        "consistent_examples": run.examples_consistent,
        "abstentions": run.abstained,
        "authority": ("Application calculations from located statements under stated assumptions. A discrepancy is "
                      "not evidence of author error, and agreement does not validate the analysis. Tables are not "
                      "parsed; statements that cite other work are skipped."),
    }


def safe_run(sources: Dict[str, str]) -> dict:
    """run_checks that never raises (computational checks must not break a review)."""
    try:
        return run_checks(sources)
    except Exception as exc:  # noqa: BLE001
        return {"schema_version": SCHEMA_VERSION, "origin": ORIGIN, "findings": [], "consistent_counts": {},
                "consistent_examples": [], "abstentions": {}, "error": f"{type(exc).__name__}: {exc}"}
