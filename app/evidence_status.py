"""
evidence_status.py -- the evidence status of each concern in the displayed
Critical Appraisal, derived from records the review already saved. No model
is called and no stored record is changed.

The model writes its concerns under the heading "Directly supported concerns".
That heading is the model's own claim: in a saved review it can sit above
concerns whose quotations were not authenticated, which the AI verifier
questioned, or whose cited numbers are read differently by the PDF text layer
and by Vision. The display therefore

- shows the section as "Concerns — evidence status given for each item";
- appends, to each concern's existing "Quotation authentication" line, the
  status the saved records establish, in separate terms for: an authenticated
  manuscript quotation; a general interpretation the AI verifier
  reported as supported by a located passage; a reasoned concern requiring
  verification; a concern the AI verifier disputed or questioned; and an
  unresolved PDF-text / Vision numerical conflict;
- exposes separate authentication, relevance and methodology dimensions;
- adds the deterministic statistical-consistency check where a concern
  alleges a p-value / significance contradiction.

The finding's own wording is never changed, and no line is added or removed,
so report line numbers used for navigation stay valid. The stored report, the
original download, the Evidence Cards and the appendix keep the original
heading and wording.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

import evidence_cards as ec
import evidence_assessment as assessment
import quote_match as qm
import review_links as rl
import source_verification as sv
import statistical_consistency as sc

MODEL_HEADING = "directly supported concerns"
DISPLAY_HEADING = "Concerns — evidence status given for each item"
_HEADING = re.compile(r"^(#{1,6})\s*directly supported concerns\s*$", re.I)
_AUTH_LINE = re.compile(r"^\s*[-*]?\s*\**\s*Quotation authentication\s*:", re.I)
_DECIMAL = re.compile(r"^[-−]?\d*\.\d+$")


def _numerical_conflicts(text: str, records: Sequence[dict]) -> List[str]:
    """Cells where a decimal value the concern cites is read differently by
    the PDF text layer and by Vision (both readings stay in the record)."""
    cited = {t.text for t in qm.tokens(text) if _DECIMAL.match(t.text)}
    found = []
    for record in records or []:
        if record.get("state") != "unresolved_difference":
            continue
        for diff in record.get("differences") or []:
            hit = cited & (set(diff.get("text_tokens") or []) ^ set(diff.get("vision_tokens") or []))
            if hit and assessment.conflict_applies(text, record, diff):
                found.append(f"Table {record.get('table')} row \"{diff.get('row')}\"")
    return list(dict.fromkeys(found))


def _key(text: str) -> tuple:
    """Identity of a finding's statement: its words, numbers and symbols in
    order, ignoring only quotation marks, case and spacing (quote_match's
    documented normalisation). Not a similarity measure."""
    return tuple(t.text for t in qm.tokens(rl.statement(text)))


def labels(disposition: Optional[dict], authenticated: bool, conflicts: List[str]) -> List[str]:
    out: List[str] = []
    if authenticated:
        out.append("authenticated manuscript quotation (wording and location only)")
    if disposition is None:
        out.append("no verification record could be linked to this concern exactly; "
                   "see its Evidence Card")
    else:
        verdict, outcome = disposition.get("verdict") or "", disposition.get("outcome") or ""
        if outcome == "kept_supported" and disposition.get("quote_located"):
            out.append("the AI verifier reported support using a located passage; evidence relevance and methodological correctness remain unassessed, "
                       "according to the AI verifier (not independently verified)")
        elif outcome == "kept_corrected":
            out.append("disputed: the AI verifier proposed a correction citing a located passage; "
                       "neither assessment is established")
        elif outcome == "kept_disputed":
            out.append("disputed: the AI verifier objected, citing a located passage; "
                       "neither assessment is established")
        elif verdict in ("correct", "reject"):
            what = "correction" if verdict == "correct" else "objection"
            text = (f"questioned by the AI verifier, which could not support its proposed {what} "
                    "with a located manuscript passage")
            if ec.matches_item_text(disposition.get("quote") or "", disposition.get("original") or ""):
                text += " (it quoted the finding's own wording)"
            out.append(text)
            out.append("reasoned concern requiring verification")
        else:
            out.append("reasoned concern requiring verification" if not authenticated else
                       "methodological interpretation not verified")
    if conflicts:
        out.append("unresolved PDF-text / Vision numerical conflict in a value it cites ("
                   + "; ".join(conflicts) + "; both readings retained)")
    return out


def present(report: str, source_verification: Optional[dict],
            sources: Optional[Dict[str, str]]) -> str:
    """The displayed appraisal with evidence status. Returns the report
    unchanged when no verification record was saved."""
    verification = (source_verification or {}).get("verification") or {}
    dispositions = [d for d in verification.get("dispositions") or [] if d.get("kind") == "concern"]
    if not report or not dispositions:
        return report
    numerical = (source_verification or {}).get("numerical_evidence") or []
    lines = report.split("\n")
    by_statement: Dict[tuple, List[dict]] = {}
    for d in dispositions:
        by_statement.setdefault(_key(d.get("original") or ""), []).append(d)
    for item in sv.extract_items(report):
        if item.kind != "concern":
            continue
        matches = by_statement.get(_key(item.text), [])
        disposition = matches[0] if len(matches) == 1 else None
        auth = next((n for n in range(item.start, min(item.end, len(lines)))
                     if _AUTH_LINE.match(lines[n])), None)
        if auth is None:
            continue
        # Authenticate the original finding's quotations, not the verifier's
        # separate quotation and not a saved display label.
        conflicts = _numerical_conflicts(item.text, numerical)
        dims = assessment.dimensions(ec._item_quotes(item.text), sources, conflicts=conflicts)
        authenticated = dims['source_authentication']['state'] == 'authenticated'
        if disposition:
            disposition = dict(disposition)
            disposition['quote_located'] = bool(sv._located(disposition.get('quote') or '', sources or {}))
        status = labels(disposition, authenticated, conflicts)
        status += ["source authentication: " + dims['source_authentication']['label'].lower(),
                   "evidence relationship: " + dims['evidence_relationship']['label'].lower(),
                   "methodological assessment: not assessed"]
        addition = " Evidence status: " + "; ".join(status) + "."
        check = sc.describe(sc.assess(item.text, sources or {}, numerical))
        if check:
            addition += " Statistical check (automated, deterministic): " + check
        import review_pipeline as rp
        base = rp.quotation_authentication_line(item.text, sources) if sources else lines[auth].split(' Evidence status:', 1)[0]
        lines[auth] = base.rstrip() + addition
    for n, line in enumerate(lines):
        heading = _HEADING.match(line)
        if heading:
            lines[n] = heading.group(1) + " " + DISPLAY_HEADING
            break
    return "\n".join(lines)
