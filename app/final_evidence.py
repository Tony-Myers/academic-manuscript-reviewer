"""
final_evidence.py -- token-budgeted final-synthesis input with manuscript evidence
and deterministic statistical records.

Admission priority (what is kept when capacity is short), applied in this order:

1. Fixed instructions and table readings (essential; never reduced here).
2. The observation register with every original ID and wording (identity).
   Only if it cannot fit is the existing ``observation_accounting`` reduction
   used, which omits IDs explicitly and records them.
3. Deterministic statistical records (compact; qualifications always kept;
   individual records are dropped only in the documented order below).
4. Source evidence, each document separately identified (D1, D2, ...):
   whole_sources             every source's complete extracted text;
   primary_whole_plus_index  the primary manuscript complete, supplementary
                             files by shared index passages;
   shared_evidence_index     each unique passage once, with all linked
                             observation IDs, prioritised for consequential
                             decisions.
   A complete-text mode is chosen only when the whole request (instructions,
   full register, statistical records, source metadata) fits with the full
   generation reservation and safety margin; the final measurement decides.
5. File-level synthesis (Stage 3A): a protected share (FILE_SUMMARY_FLOOR_SHARE)
   reserved before evidence is packed, plus whatever evidence leaves; whole
   verbatim items selected by a fixed priority rule and receipted. It is
   model-generated and labelled as not evidence. Final-validation reductions
   remove file-level items above the protected share first, then evidence,
   then file-level items within the share, then statistical records.
6. The disposition contract (observation_accounting.closing_contract) is the
   last text in the request.

Nothing here judges support. A located passage is only located; relevance is a
retrieval candidate; support, partial support and contradiction are left
unresolved for the model and the later verification stage.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Optional, Tuple

import token_budget as tb

FLAG = "QWEN_FINAL_EVIDENCE"
MODE_ADAPTIVE = "adaptive"
MODE_LEGACY = "legacy"

EVIDENCE_STATUS = ("located: literal text from the extracted manuscript; relevance to linked observations "
                   "is a retrieval candidate (unassessed); support: unresolved (not assessed: neither "
                   "support, partial support nor contradiction has been established)")


def evidence_mode() -> str:
    import os
    value = (os.environ.get(FLAG) or MODE_ADAPTIVE).strip().lower()
    return MODE_LEGACY if value == MODE_LEGACY else MODE_ADAPTIVE


# ---------------------------------------------------------------------------
# Deterministic statistical records
# ---------------------------------------------------------------------------

STATUS_TEXT = {
    "verified_numerical_inconsistency": "reproducible discrepancy under stated assumptions (manually verified provenance)",
    "conditional_inconsistency": "conditional discrepancy requiring clarification",
    "suspicious_unverified_result": "suspicious pattern, unverified (not evidence of error)",
    "consistent_under_stated_assumptions": "consistent under stated assumptions",
}
# Order in which individual records are dropped when space is short: least
# decision-relevant first. Group headers and qualifications are never dropped.
_DROP_ORDER = ("consistent_under_stated_assumptions", "missing_information", "suspicious_unverified_result",
               "conditional_inconsistency", "verified_numerical_inconsistency")


def status_text(finding: Dict[str, Any]) -> str:
    classification = finding.get("classification")
    if classification == "missing_information":
        status = str(finding.get("status") or "")
        if status.startswith("unsupported"):
            return "unsupported reconstruction (no substitute test applied)"
        return "missing information"
    return STATUS_TEXT.get(classification, str(classification))


def _location(finding: Dict[str, Any]) -> Dict[str, Any]:
    p = finding.get("provenance") or {}
    occurrences = p.get("occurrences") or []
    if occurrences and not p.get("table"):
        tables = sorted({str((o.get("provenance") or {}).get("table")) for o in occurrences})
        pages = sorted({(o.get("provenance") or {}).get("page") for o in occurrences}, key=lambda x: (x is None, x))
        rows = sorted({str((o.get("provenance") or {}).get("row")) for o in occurrences})
        source = next(((o.get("provenance") or {}).get("source") for o in occurrences), None)
        return {"source": source, "tables": tables, "pages": pages, "rows": rows}
    return {"source": p.get("source"), "tables": [str(p["table"])] if p.get("table") else [],
            "pages": [p.get("page")] if p.get("page") is not None else [],
            "rows": [str(p["row"])] if p.get("row") else []}


def statistical_records(bundle: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Compact records; every value is copied from the bundle unchanged."""
    records = []
    for f in (bundle or {}).get("findings") or []:
        loc = _location(f)
        calc = f.get("calculation") or {}
        inputs = f.get("original_inputs") or {}
        reported = f.get("reported_result") or {}
        p = calc.get("p_value")
        records.append({
            "id": f.get("id"), "check": f.get("check"), "classification": f.get("classification"),
            "status": status_text(f), "location": loc,
            "reported": (f"p {reported.get('operator') or '='} {reported.get('raw')}"
                         if reported.get("raw") is not None else None),
            # Same rendering as statistical_verification's own explanation text.
            "reconstructed": (f"{p:.8g}" if isinstance(p, (int, float)) and p else
                              ("below floating-point range (not an exact zero)" if p == 0 else None)),
            "procedure": f.get("check", "").replace("summary_", "") if str(f.get("check", "")).startswith("summary_") else None,
            "original_test": inputs.get("reported_method") if inputs else None,
            "conditional": f.get("classification") != "verified_numerical_inconsistency",
            "established": f.get("classification") == "verified_numerical_inconsistency",
            "assumptions": [a.get("assumption") + ("" if a.get("established") else " (not established)")
                            for a in f.get("assumptions") or []],
            "explanation": f.get("explanation"),
        })
    return records


def _group_key(r: Dict[str, Any]) -> Tuple:
    loc = r["location"]
    return (r["check"], loc.get("source"), tuple(loc.get("tables") or ()), tuple(r["assumptions"]))


def render_statistics(records: List[Dict[str, Any]], bundle: Optional[Dict[str, Any]],
                      omitted: List[str]) -> str:
    if not records and not omitted and not (bundle or {}).get("extraction_issues"):
        return ""
    lines = [
        "\nDeterministic statistical records (host calculations from the extracted values, not model output).",
        "Every record is conditional on its stated assumptions and on the extracted values being correct.",
        "Status vocabulary: reproducible discrepancy under stated assumptions | conditional discrepancy requiring "
        "clarification | missing information | unsupported reconstruction (no substitute test applied) | "
        "consistent under stated assumptions | suspicious pattern, unverified.",
        "Do not describe a conditional discrepancy as an established error: a reconstructed p-value can differ "
        "because the original test, design, spread type or comparison differs. Do not invent the original test. "
        "Rows in one group share one procedure or reporting question; do not present each row as a separate "
        "criticism. These records do not replace or resolve any observation.",
    ]
    groups: Dict[Tuple, List[Dict[str, Any]]] = {}
    for r in records:
        groups.setdefault(_group_key(r), []).append(r)
    assumption_sets: Dict[Tuple, str] = {}
    for r in records:
        if r["assumptions"] and tuple(r["assumptions"]) not in assumption_sets:
            label = f"A{len(assumption_sets) + 1}"
            assumption_sets[tuple(r["assumptions"])] = label
            lines.append(f"Assumption set {label}: " + "; ".join(r["assumptions"]))
    for n, (key, members) in enumerate(groups.items(), 1):
        first = members[0]
        loc = first["location"]
        where = ", ".join(filter(None, [str(loc.get("source") or "source not recorded"),
                                        ("Table " + "/".join(loc["tables"])) if loc.get("tables") else "",
                                        ("p." + ",".join(str(p) for p in loc["pages"] if p is not None)) if loc.get("pages") else ""]))
        lines.append(f"G{n} {first['check']} — {where}")
        if first["assumptions"]:
            lines.append(f"  Assumptions: set {assumption_sets[tuple(first['assumptions'])]} (none established)"
                         if all("(not established)" in a for a in first["assumptions"])
                         else f"  Assumptions: set {assumption_sets[tuple(first['assumptions'])]}")
        if first["procedure"]:
            test = first["original_test"] or "unspecified"
            lines.append(f"  Reconstruction procedure: {first['procedure']}; original test in manuscript: "
                         f"{'not stated' if test == 'unspecified' else test}")
        for r in members:
            if r["procedure"]:
                row = "; ".join(r["location"].get("rows") or []) or "row not recorded"
                lines.append(f"  - {r['id']} row \"{row}\": reported {r['reported'] or 'not identified'}; "
                             f"reconstructed {r['procedure']} p = {r['reconstructed'] or 'not calculated'}; "
                             f"status: {r['status']}")
            else:
                lines.append(f"  - {r['id']}: status: {r['status']}. {r['explanation']}")
    for issue in (bundle or {}).get("extraction_issues") or []:
        lines.append(f"  Extraction issue: {issue.get('status')}: {issue.get('reason') or ''}".rstrip())
    if omitted:
        lines.append("  Not supplied for capacity (still in the statistical verification export): " + ", ".join(omitted))
    return "\n".join(lines) + "\n"


def statistics_block(bundle: Optional[Dict[str, Any]], budget: "tb.Budget", room: int) -> Tuple[str, Dict[str, Any]]:
    records = statistical_records(bundle)
    omitted: List[str] = []
    ranked = sorted(records, key=lambda r: _DROP_ORDER.index(r["classification"]) if r["classification"] in _DROP_ORDER else -1)
    keep = list(records)
    text = render_statistics(keep, bundle, omitted)
    while text and budget.count(text) > room and keep:
        victim = ranked.pop(0)
        keep = [r for r in keep if r["id"] != victim["id"]]
        omitted.append(victim["id"])
        text = render_statistics(keep, bundle, omitted)
    if text and budget.count(text) > room:
        text = ""
        omitted = [r["id"] for r in records]
    receipt = {"available": bool(bundle), "records_available": len(records), "records_supplied": len(keep) if text else 0,
               "omitted_ids": omitted, "tokens": budget.count(text) if text else 0,
               "error": None if bundle is None or (bundle or {}).get("findings") is not None else "bundle without findings",
               "authority": "Copied from deterministic statistical verification; values and classifications unchanged."}
    return text, receipt


# ---------------------------------------------------------------------------
# Manuscript evidence
# ---------------------------------------------------------------------------

_PAGE = re.compile(r"\[Page\s+(\d+)\]")


def source_roles(manuscripts: Dict[str, str], primary_source: Optional[str]) -> Dict[str, str]:
    """primary manuscript first, then supplementary files, in upload order."""
    names = list(manuscripts)
    primary = primary_source if primary_source in manuscripts else (names[0] if names else None)
    return {n: ("primary manuscript" if n == primary else "supplementary file") for n in
            ([primary] if primary else []) + [n for n in names if n != primary]}


def manuscript_block(manuscripts: Dict[str, str], source_refs: Dict[str, str],
                     extraction_notes: Optional[List[str]] = None,
                     roles: Optional[Dict[str, str]] = None) -> Tuple[str, Dict[str, Any]]:
    """Complete extracted text of each given source, each separately identified."""
    roles = roles or {n: "manuscript" for n in manuscripts}
    parts = ["\nComplete source text (each source below is its complete extracted text; this is source "
             "evidence, not a summary).",
             "It is the PDF text layer as extracted: wording is literal, but line breaks, hyphenation, table layout "
             "and symbols may be imperfect, and figures/images were not read. Quote it exactly, citing the source "
             "reference and [Page N]. Presence of text does not establish that it supports any observation."]
    pages_seen: Dict[str, List[int]] = {}
    for name in roles:
        if name not in manuscripts:
            continue
        text = manuscripts[name]
        ref = source_refs.get(name) or name
        pages = [int(p) for p in _PAGE.findall(text)]
        pages_seen[name] = pages
        span = (f"pages {min(pages)}–{max(pages)}; page markers [Page N] retained" if pages
                else "no page markers in the extracted text; page locations unknown")
        notes = [n for n in (extraction_notes or []) if n.startswith(name + ":") or (": " not in n and len(roles) == 1)][:4]
        status = "text layer empty or not extracted" if not text.strip() else "PDF text layer"
        parts.append(f"Source {ref} = {name} ({roles[name]}); extraction: {status}; {span}."
                     + (" Extraction notes: " + " | ".join(notes) if notes else ""))
        parts.append(f'<<<SOURCE {ref} BEGIN>>>\n' + text.strip("\n") + f'\n<<<SOURCE {ref} END>>>')
    return "\n".join(parts) + "\n", {"sources": [n for n in roles if n in manuscripts], "pages": pages_seen}


def coverage_statement(roles: Dict[str, str], refs: Dict[str, str], complete: List[str],
                       indexed: List[str], extraction_notes: Optional[List[str]] = None) -> str:
    """How each source is represented, and what an absence claim may rest on."""
    def label(n):
        return f"{refs.get(n) or n} ({roles.get(n, 'source')}, {n})"
    lines = ["\nSource coverage in this request:"]
    for n in roles:
        how = ("complete extracted text" if n in complete else
               "selected passages only" if n in indexed else "not represented by text in this request")
        lines.append(f"- {label(n)}: {how}")
    lines.append("Absence statements: say a detail is not reported in a source only if that source is supplied as "
                 "complete extracted text above; for a source represented by selected passages, say it was not "
                 "located in the supplied passages. Distinguish 'not reported in the primary manuscript' from 'not "
                 "reported in any supplied document', and use the second only when every relevant source is supplied "
                 "complete. Supplementary material can support, qualify or answer a concern about the primary "
                 "manuscript; attribute it to its own source reference. Extraction can be incomplete even when all extracted text is supplied: distinguish not located, not assessable because extraction is incomplete, and not supplied because of context limits. Never infer absence from retrieval failure.")
    if extraction_notes:
        lines.append("Extraction limitations (not evidence of manuscript absence):")
        lines.extend("- " + str(note) for note in extraction_notes)
    return "\n".join(lines) + "\n"


_ABSENCE = re.compile(r"\b(?:not (?:reported|specified|stated|described|provided|given|defined|shown|mentioned|clear)"
                      r"|no (?:\w+ ){0,3}(?:reported|information|details?|description|mention)|missing|absent|"
                      r"unclear|lacks?|without)\b", re.I)


def _tier(o: Dict[str, Any], disputed_tables: set) -> Tuple[int, str]:
    """Priority for consequential decisions (lower first); not a validity judgement."""
    fd = o.get("file_decision") or {}
    disposition = fd.get("disposition")
    problems = " ".join(fd.get("problems") or []).upper()
    semantics = " ".join(str(t.get("semantic_validation", "")) + " " + str(t.get("semantic_relationship", ""))
                         for t in o.get("transformations") or []).lower()
    tables = {m.lower() for m in re.findall(r"(?i)\btable\s+([A-Za-z0-9]+)", o.get("original", ""))}
    if disposition == "Excluded":
        return 1, "proposed exclusion"
    if disposition in ("Merged", "SupportingEvidence"):
        return 2, "proposed consolidation"
    if "contradict" in semantics or "incompatible" in semantics or "RELATIONSHIP" in problems:
        return 3, "contradictory or incompatible proposal"
    if "NUMERICAL" in problems or ({(o.get("source"), t) for t in tables} & disputed_tables):
        return 4, "disputed numerical result"
    if o.get("component_role") == "interpretation_or_concern" or "methodolog" in str(o.get("section", "")).lower():
        return 5, "methodological concern"
    if _ABSENCE.search(o.get("original", "")):
        return 6, "claim about absent methods or outcomes"
    if disposition == "Unresolved" or not fd.get("complete", True):
        return 7, "other unresolved observation"
    return 8, "other observation"


def _disputed_tables(statistics: Optional[Dict[str, Any]], numerical_records: Optional[List[Dict[str, Any]]]) -> set:
    tables = set()
    for f in (statistics or {}).get("findings") or []:
        if f.get("classification") in ("conditional_inconsistency", "verified_numerical_inconsistency", "suspicious_unverified_result"):
            provenances=[f.get("provenance") or {}]
            provenances.extend(o.get("provenance") or {} for o in provenances[0].get("occurrences", []))
            for provenance in provenances:
                if provenance.get("table") is not None:
                    tables.add((provenance.get("source"),str(provenance["table"]).lower()))
    for r in numerical_records or []:
        if r.get("state") == "unresolved_difference" and r.get("table"):
            tables.add((r.get("source"), str(r["table"]).lower()))
    return tables


def index_candidates(observations: List[Dict[str, Any]], aliases: Dict[str, str], source_refs: Dict[str, str],
                     disputed_tables: set) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Unique passages with every linked observation; counts candidates once each."""
    unique: Dict[str, Dict[str, Any]] = {}
    total = 0
    orientation, empty = [], []
    for o in observations:
        tier, reason = _tier(o, disputed_tables)
        for p in o.get("source_passages") or []:
            total += 1
            text = p.get("text") or ""
            if not text.strip():
                empty.append(aliases[o["id"]])
                continue
            if p.get("selection_role") == "orientation_only":
                orientation.append(aliases[o["id"]])
                continue
            key = hashlib.sha256(json.dumps([p.get("source") or o.get("source"), p.get("page"), text], ensure_ascii=False).encode()).hexdigest()
            entry = unique.setdefault(key, {
                "key": key, "source": p.get("source") or o.get("source"), "manuscript_id": source_refs.get(p.get("source") or o.get("source")),
                "page": p.get("page"), "section": p.get("section"), "text": text,
                "method": p.get("extraction_method") or p.get("method") or "PDF text layer (method not recorded)",
                "linked": [], "questions": [], "observation_origins": {}, "resolution_questions": [], "observation_records": [], "statistical_context": False, "tier": tier, "priority_reason": reason, "first": len(unique)})
            if aliases[o["id"]] not in entry["linked"]:
                entry["linked"].append(aliases[o["id"]])
                entry["questions"].append(o.get("original", ""))
                entry["observation_origins"][aliases[o["id"]]] = o.get("source")
                entry["observation_records"].append({"alias": aliases[o["id"]], "text": o.get("original", ""),
                    "origin": o.get("source"), "file_decision": dict(o.get("file_decision") or {})})
                referenced = re.findall(r"(?i)\btable\s+([A-Za-z0-9]+)", o.get("original", ""))
                located_tables={t.lower() for t in re.findall(r"(?i)\btable\s+([A-Za-z0-9]+)", text)}
                relevant_tables={t.lower() for t in referenced
                                 if entry["source"] is not None and entry["source"] == o.get("source")
                                 and (entry["source"], t.lower()) in disputed_tables}
                # A question about one table must not boost a fragment explicitly
                # labelled as another. Cropped fragments with no label remain
                # candidates with unresolved provenance, not automatic exclusions.
                statistical_context=bool(relevant_tables and
                                         (not located_tables or relevant_tables & located_tables))
                entry["observation_records"][-1]["statistical_context"]=statistical_context
                entry["statistical_context"] |= statistical_context

                if not o.get("file_decision") or "?" in o.get("original", "") or (o.get("file_decision") or {}).get("disposition") in ("Unresolved", "VerificationQuestion"):
                    entry["resolution_questions"].append(o.get("original", ""))
            if tier < entry["tier"]:
                entry["tier"], entry["priority_reason"] = tier, reason
    entries = sorted(unique.values(), key=lambda e: (e["tier"], -len(e["linked"]), e["first"]))
    return entries, {"total_candidate_passages": total, "unique_passages_available": len(entries),
                     "orientation_only_ids": sorted(set(orientation)), "empty_passage_ids": sorted(set(empty))}


def order_entries(entries: List[Dict[str, Any]], supplied_aliases: set) -> List[Dict[str, Any]]:
    """Order candidate evidence for unresolved analytical needs.

    Supplied observations precede deferred ones. Fragment links do not resolve
    questions. Procedural assertions, qualifications, contested decisions,
    source coverage and bounded packing cost guide selection conservatively.
    """
    from evidence_selection import order_candidates
    return order_candidates(entries, supplied_aliases)


def render_index_entry(n: int, e: Dict[str, Any], text: str, excerpt: Optional[List[int]]) -> str:
    page = f"p.{e['page']}" if e.get("page") is not None else "page unknown"
    truncation = (f"exact excerpt {excerpt[0]}–{excerpt[1]} of {excerpt[2]} characters (context omitted)"
                  if excerpt else "complete retrieved fragment (not necessarily the complete section)")
    return (f"{e.get('stable_id') or f'X{n}'} | {e.get('manuscript_id') or e.get('source') or 'source not recorded'} {page} | "
            f"section: {e.get('section') or 'not recorded'} | method: {e['method']} | "
            f"linked: {', '.join(e['linked'])} | selection: retrieval candidate; priority: {e['priority_reason']} | "
            f"{truncation} | status: located; relevance unassessed; support unresolved\n"
            f'"""\n{text.strip()}\n"""\n')


INDEX_HEADER = ("\nShared evidence index (literal passages from the extracted text; each passage appears once "
                "with fragment-association IDs and its own source reference; a fragment association does not mean its relevant clause survived excerpting). " + EVIDENCE_STATUS + ". Passages "
                "not listed may still exist in the source, so absence from this index is not evidence of absence.\n")


def build_index(entries: List[Dict[str, Any]], budget: "tb.Budget", room: int,
                header: str = INDEX_HEADER) -> Tuple[str, Dict[str, Any]]:
    from evidence_selection import pack_index
    return pack_index(entries, budget, room, header, render_index_entry)


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

_SUMMARY_MARKER, _SUMMARY_END = '\nFile summaries:\n"""\n', '\n"""'

# When the full register cannot fit, these shares of the user-text capacity
# remaining after the fixed instructions are kept for evidence and statistical
# records, so the fallback never spends everything on observations. They are
# proportions of whatever context is configured, not fixed token counts.
EVIDENCE_FLOOR_SHARE = 0.15
STATISTICS_FLOOR_SHARE = 0.10
# Stage 3A: the existing file-level synthesis keeps a protected share as well.
# It is model-generated intermediate output, never evidence; it is protected
# because it carries the cross-chunk consolidation that the final call would
# otherwise have to rebuild from individual observations.
FILE_SUMMARY_FLOOR_SHARE = 0.10
FILE_SUMMARY_FLAG = "QWEN_FILE_SUMMARY_FLOOR_SHARE"   # 0 disables the protection (previous behaviour)


def file_summary_floor_share() -> float:
    import os
    raw = os.environ.get(FILE_SUMMARY_FLAG, "").strip()
    try:
        value = float(raw) if raw else FILE_SUMMARY_FLOOR_SHARE
    except ValueError:
        value = FILE_SUMMARY_FLOOR_SHARE
    return min(0.5, max(0.0, value))

FILE_SUMMARY_AUTHORITY = (
    "File-level synthesis (model-generated earlier in this pipeline; NOT evidence; may contain errors). Use it to "
    "find issues already consolidated across sections; accept a point only where passages, tables or statistical "
    "records support it, and never cite it. Items are verbatim.\n")

_FILE_SECTIONS = {'file synopsis': 'N', 'strongly supported strengths': 'S', 'strongly supported concerns': 'C',
                  'reporting limits or ambiguities': 'R', 'questions raised by this file': 'Q'}
_SECTION_RANK = {'C': 0, 'Q': 1, 'R': 1, 'N': 2, 'S': 3, 'U': 4}   # questions and limits rank together
_SIGNALS = {
    'statistical': re.compile(r'p[\s-]?values?|\bP\s*[=<>]|statistic|\btests?\b|significan|\bSDs?\b|\bSEs?\b|'
                              r'reconstruct|inconsisten|discrepan|multipl(?:e|icity)|effect size|confidence interval|'
                              r'\bpower\b', re.I),
    'causal_or_design': re.compile(r'causal|confound|randomi[sz]|allocat|baseline|comparab|exchangeab|blind|bias|'
                                   r'quasi|control group|assign', re.I),
    'interpretation_limit': re.compile(r'not (?:operationally )?defined|operational|not reported|unclear|'
                                       r'cannot be (?:verified|assessed|determined)|overstat|\bclaims?\b|framing|'
                                       r'not established|\babsent\b|limitation|proxy|outcome measure', re.I),
    'scope_of_conclusions': re.compile(r'contribution|abstract|\btitle\b|conclusion|generali[sz]|component|'
                                       r'validat\w*|applied to|not connect', re.I),
}


def file_summary_units(joined_text: str) -> List[Dict[str, Any]]:
    """Whole items of the file-level synthesis, in order, with their file-stage labels.

    Labels follow observation_accounting.target_catalog (bullets; otherwise
    explicit label paragraphs such as "**C1.**"; otherwise numbered items), via
    the shared observation_accounting.file_item_layout; prose outside items
    (for example a synopsis paragraph) is a unit of its own. Nothing is rewritten.
    """
    import observation_accounting as oa
    units: List[Dict[str, Any]] = []
    blocks = re.split(r'(?m)^(?=# File: )', joined_text or '')
    for block in blocks:
        if not block.strip():
            continue
        lines = block.rstrip('\n').splitlines()
        name = lines[0][len('# File: '):].strip() if lines and lines[0].startswith('# File: ') else ''
        body_lines = lines[1:] if name else lines
        catalog, _ = oa.target_catalog('\n'.join(body_lines), 'file')
        by_text = {}
        for label, text in catalog.items():
            by_text.setdefault(text, label)
        heading, section, buf, paragraph_n = '', 'U', [], 0
        heading_re = re.compile(r'^\s*#{1,6}\s+(.+?)\s*#*\s*$')
        spans = []

        def flush():
            nonlocal buf
            if any(l.strip() for l in buf):
                spans.append((heading, section, '\n'.join(buf).strip('\n')))
            buf = []
        # Stage 3D (A3): item starts come from the same layout as target_catalog
        # (bullets; otherwise "**C1.**"-style label paragraphs; otherwise numbered
        # items), so units and validation targets can never disagree.
        layout, _ = oa.file_item_layout(body_lines)
        for entry in layout:
            line = entry['line']
            if entry['heading']:
                m = heading_re.match(line)
                flush(); heading = line; section = _FILE_SECTIONS.get(m.group(1).strip(' *').lower(), 'U'); continue
            if entry['start']:
                flush()
            buf.append(line)
        flush()
        for n, (head, sec, text) in enumerate(spans):
            label = by_text.get(text.rstrip())
            if label is None:
                paragraph_n += 1
                label = f'{sec}-text{paragraph_n}'
            signals = sorted(k for k, rx in _SIGNALS.items() if rx.search(text))
            units.append({'file': name, 'heading': head, 'section': sec, 'label': label, 'text': text,
                          'order': len(units), 'signals': signals,
                          'sha256': hashlib.sha256(text.encode()).hexdigest()})
    return units


_STOP = {'that', 'this', 'with', 'from', 'were', 'which', 'their', 'there', 'these', 'those', 'have', 'been',
         'than', 'whether', 'between', 'within', 'about', 'into', 'only', 'also', 'such', 'does', 'each', 'other',
         'what', 'when', 'where', 'under', 'over', 'more', 'most', 'some', 'they', 'them', 'will', 'would', 'could',
         'should', 'because', 'reported', 'manuscript', 'evidence', 'table', 'tables'}


def _content_words(text: str) -> set:
    return {w for w in re.findall(r"[a-z][a-z'-]{3,}", text.lower()) if w not in _STOP}


def _unit_priority(u: Dict[str, Any], covered: Optional[set] = None) -> Tuple:
    """Section class, then methodological signal groups, then novelty against the items already
    selected (items mostly repeating selected text rank later), then original order."""
    words = _content_words(u['text'])
    redundancy = round(len(words & covered) / len(words), 1) if covered and words else 0.0
    return (_SECTION_RANK.get(u['section'], 4), -len(u['signals']), redundancy, u['order'])


def render_file_summary(units: List[Dict[str, Any]], selected: set) -> str:
    """Selected units verbatim, grouped under their original file and heading, in original order."""
    out, last_file, last_heading = [], None, None
    for u in units:
        if u['order'] not in selected:
            continue
        if u['file'] != last_file:
            if u['file']:
                out.append(f"# File: {u['file']}")
            last_file, last_heading = u['file'], None
        if u['heading'] and u['heading'] != last_heading:
            out.append(u['heading'])
            last_heading = u['heading']
        out.append(u['text'])
    return '\n'.join(out)


def select_file_summary(units: List[Dict[str, Any]], budget: "tb.Budget", room: int) -> Tuple[set, int]:
    """Deterministic greedy selection of whole units within ``room`` tokens.

    At each step the best remaining unit by _unit_priority (recomputed against
    what is already selected) is added if it fits; otherwise it is skipped."""
    selected: set = set()
    covered: set = set()
    remaining = list(units)
    while remaining:
        remaining.sort(key=lambda u: _unit_priority(u, covered))
        u = remaining.pop(0)
        trial = selected | {u['order']}
        if budget.count(FILE_SUMMARY_AUTHORITY + render_file_summary(units, trial)) <= room:
            selected = trial
            covered |= _content_words(u['text'])
    tokens = budget.count(FILE_SUMMARY_AUTHORITY + render_file_summary(units, selected)) if selected else 0
    return selected, tokens


def _drop_order(units: List[Dict[str, Any]], selected: set) -> List[int]:
    """Selected units from lowest to highest priority (inverse of the selection order)."""
    order, covered = [], set()
    remaining = [u for u in units if u['order'] in selected]
    while remaining:
        remaining.sort(key=lambda u: _unit_priority(u, covered))
        u = remaining.pop(0)
        order.append(u['order'])
        covered |= _content_words(u['text'])
    return list(reversed(order))


def file_summary_receipt(units: List[Dict[str, Any]], selected: set, tokens: int, floor: int,
                         full_tokens: int) -> Dict[str, Any]:
    def row(u, reason=None):
        r = {'file': u['file'], 'label': u['label'], 'section': u['section'], 'signals': u['signals'],
             'chars': len(u['text']), 'sha256': u['sha256']}
        if reason: r['reason'] = reason
        return r
    included = [row(u) for u in units if u['order'] in selected]
    excluded = [row(u, 'capacity') for u in units if u['order'] not in selected]
    return {'mode': ('complete' if units and not excluded else 'selected' if included else
                     'omitted' if units else 'none'),
            'tokens': tokens, 'floor_tokens': floor, 'full_tokens': full_tokens,
            'units_total': len(units), 'units_included': len(included), 'units_excluded': len(excluded),
            'included': included, 'excluded': excluded,
            'selection_policy': 'whole verbatim items; section order concerns > questions > reporting limits > '
                                'synopsis > strengths, then number of methodological signal groups, then original order',
            'authority': 'model-generated intermediate synthesis; not evidence'}

MODE_WHOLE = "whole_sources"
MODE_PRIMARY_WHOLE = "primary_whole_plus_index"
MODE_INDEX = "shared_evidence_index"


def deferred_block(observations: List[Dict[str, Any]], omitted: List[str], aliases: Dict[str, str],
                   source_refs: Dict[str, str]) -> str:
    """Compact, explicit list of observations not supplied in full (no wording is cut)."""
    if not omitted:
        return ""
    wanted = set(omitted)
    groups: Dict[Tuple, List[str]] = {}
    for o in observations:
        if o["id"] in wanted:
            key = (source_refs.get(o.get("source")) or str(o.get("source")), o.get("chunk"),
                   ",".join(map(str, o.get("pages") or [])) or "?")
            groups.setdefault(key, []).append(aliases.get(o["id"], o["id"]))
    lines = ["\nObservations not supplied in this request (capacity). Their wording is not shown, so do not "
             "dispose of, merge or exclude them and do not list them in the trailer; they remain unresolved in the "
             "register for later review. Some may concern the same issues as supplied observations."]
    for (ref, chunk, pages), ids in groups.items():
        lines.append(f"- {ref} chunk {chunk} p.{pages}: {', '.join(ids)}")
    return "\n".join(lines) + "\n"


def _source_refs(observations: List[Dict[str, Any]], aliases: Dict[str, str],
                 manuscripts: Optional[Dict[str, str]]) -> Dict[str, str]:
    refs: Dict[str, str] = {}
    for o in observations:
        m = re.match(r"(D\d+)O\d+$", aliases.get(o["id"], ""))
        if m and o.get("source") not in refs:
            refs[o.get("source")] = m[1]
    used = set(refs.values())
    for name in manuscripts or {}:
        if name not in refs:
            n = 1
            while f"D{n}" in used:
                n += 1
            refs[name] = f"D{n}"
            used.add(refs[name])
    return refs


def _priority(observations: List[Dict[str, Any]], disputed: set) -> List[str]:
    indexed = list(enumerate(observations))
    return [o["id"] for _, o in sorted(indexed, key=lambda p: (_tier(p[1], disputed)[0], p[0]))]


def assemble(fixed: str, joined_text: str, observations: List[Dict[str, Any]], budget: "tb.Budget", *,
             manuscripts: Optional[Dict[str, str]] = None, statistics: Optional[Dict[str, Any]] = None,
             numerical_records: Optional[List[Dict[str, Any]]] = None,
             extraction_notes: Optional[List[str]] = None,
             primary_source: Optional[str] = None) -> Tuple[str, Dict[str, Any]]:
    """Final user text and transport. Raises tb.CountingUnavailable if counting fails.

    Reduction order when capacity is short (deterministic):
      register overflow -> prioritised partial register + explicit deferred list,
                           with evidence, statistics and file-summary floors reserved;
      file-level items  -> lowest-priority whole items above the protected share;
      evidence          -> all sources whole -> primary whole + supplementary
                           index -> shared index -> fewer index passages;
      file-level items  -> lowest-priority whole items within the protected share;
      statistics        -> omitted after final validation (last resort).
    The register itself (all originals, IDs and provenance) is never altered.
    """
    import observation_accounting as oa
    import synthesis_integrity as integrity
    manuscripts = dict(manuscripts or {})
    cap = budget.prompt_cap - budget.planning_overhead()
    budget.decide(step="cap", prompt_cap=budget.prompt_cap, planning_overhead=budget.planning_overhead(),
                  user_text_cap=cap)
    closing = '\n\n' + oa.closing_contract('final')
    fixed_tokens = budget.count(fixed + _SUMMARY_MARKER + _SUMMARY_END + closing)
    available = cap - fixed_tokens
    disputed = _disputed_tables(statistics, numerical_records)
    priority = _priority(observations, disputed)

    # Register: every original if possible.
    def _register(limit, order=None):
        # The disposition contract is placed once, at the very end (after any
        # deferred list), so it is never displaced by the register.
        text, receipt = oa.instruction(observations, "final", limit, admit_evidence=False,
                                       compact_locations=True, order=order, contract_last=True)
        return (text[:-len(closing)] if text.endswith(closing) else text), receipt
    register, transport = _register(10 ** 9)
    aliases = {oid: alias for alias, oid in transport["aliases"].items()}
    refs = _source_refs(observations, aliases, manuscripts)
    roles = source_roles(manuscripts, primary_source) if manuscripts else {}
    for o in observations:                       # sources that only have observations
        if o.get("source") and o.get("source") not in roles:
            roles[o.get("source")] = "primary manuscript" if not roles else "supplementary file"
    register_tokens = budget.count(register)
    stats_full, _ = (statistics_block(statistics, budget, 10 ** 9) if statistics is not None else ("", {}))
    stats_tokens_full = budget.count(stats_full) if stats_full else 0
    has_evidence = bool(manuscripts) or any(o.get("source_passages") for o in observations)
    evidence_floor = int(max(0, available) * EVIDENCE_FLOOR_SHARE) if has_evidence else 0
    stats_floor = min(stats_tokens_full, int(max(0, available) * STATISTICS_FLOOR_SHARE))
    units = file_summary_units(joined_text)
    summary_full_tokens = (budget.count(FILE_SUMMARY_AUTHORITY + render_file_summary(units, {u['order'] for u in units}))
                           if units else 0)
    summary_floor = min(summary_full_tokens, int(max(0, available) * file_summary_floor_share()))
    register_mode, deferred = "full", ""
    if register_tokens > available - evidence_floor - stats_floor - summary_floor:
        # Explicit fallback: consequential observations first, in full; the
        # rest listed by ID and location only and left unresolved.
        reg_room = available - evidence_floor - stats_floor - summary_floor
        chars = len(register)
        for _ in range(8):
            chars = int(chars * max(0.02, reg_room / max(register_tokens + budget.count(deferred), 1)) * 0.97)
            register, transport = _register(max(0, chars), priority)
            deferred = deferred_block(observations, transport["omitted_ids"], aliases, refs)
            register_tokens = budget.count(register)
            if register and register_tokens + budget.count(deferred) <= reg_room:
                break
        register_mode = "prioritised_partial"
        transport["warnings"].append("OBSERVATION_REGISTER_PRIORITISED_PARTIAL")
        budget.decide(step="register_fallback", supplied=len(transport["supplied_ids"]),
                      deferred=len(transport["omitted_ids"]), evidence_floor=evidence_floor, stats_floor=stats_floor,
                      file_summary_floor=summary_floor)
    deferred_tokens = budget.count(deferred) if deferred else 0
    room = available - register_tokens - deferred_tokens
    if room < 0 or not register:
        transport.update(fixed_context_exceeded=True, register_mode=register_mode, token_budget=budget.receipt())
        return fixed, transport
    budget.decide(step="register", mode=register_mode, tokens=register_tokens,
                  supplied=len(transport["supplied_ids"]), deferred_tokens=deferred_tokens)

    # Statistical records: never take the evidence floor.
    stats_text, stats_receipt = ("", {"available": statistics is not None, "records_available": 0,
                                      "records_supplied": 0, "omitted_ids": [], "tokens": 0})
    if statistics is not None:
        stats_text, stats_receipt = statistics_block(statistics, budget,
                                                     max(stats_floor, room - evidence_floor - summary_floor))
    room -= stats_receipt["tokens"]
    # The file-level synthesis keeps its protected share; evidence uses the rest.
    summary_reserved = min(summary_floor, max(0, room - evidence_floor))   # never below the evidence floor
    room -= summary_reserved

    # Evidence.
    from evidence_selection import retrieve_candidates
    evidence_observations, retrieval_receipt = retrieve_candidates(observations, manuscripts)
    entries, available_ev = index_candidates(evidence_observations, aliases, refs, disputed)
    available_ev["cross_document_retrieval"] = retrieval_receipt
    supplied_aliases = {aliases[i] for i in transport["supplied_ids"] if i in aliases}
    entries = order_entries(entries, supplied_aliases)
    complete_allowed = register_mode == "full" and not stats_receipt.get("omitted_ids")
    primary = next((n for n, r in roles.items() if r == "primary manuscript" and n in manuscripts), None)

    by_key_source = {e["key"]: e.get("source") for e in entries}

    def build_mode(mode: str, space: int) -> Tuple[str, Dict[str, Any]]:
        whole_names = (list(n for n in roles if n in manuscripts) if mode == MODE_WHOLE else
                       [primary] if mode == MODE_PRIMARY_WHOLE and primary else [])
        indexed = [n for n in roles if n not in whole_names]
        statement = coverage_statement(roles, refs, whole_names, indexed, extraction_notes)
        whole_text, info = (manuscript_block({n: manuscripts[n] for n in whole_names}, refs, extraction_notes,
                                             {n: roles[n] for n in whole_names}) if whole_names else ("", {}))
        cost = budget.count(statement) + (budget.count(whole_text) if whole_text else 0)
        if cost > space:
            return "", {"mode": mode, "fits": False, "tokens_needed": cost,
                            "tokens": 0, "admitted": [], "excluded": [{"key":e["key"],"linked":e["linked"],"reason":"coverage_metadata_capacity"} for e in entries],
                            "passages_admitted":0, "passages_excluded":len(entries),
                            "sources_complete":[], "sources_passages_only":[], "sources_not_represented":list(roles),
                            "roles":roles, "source_refs":refs}
        pool = [e for e in entries if e.get("source") not in whole_names]
        index_text, index_receipt = (build_index(pool, budget, space - cost) if pool else
                                     ("", {"admitted": [], "excluded": [], "tokens": 0}))
        # Restate coverage from what was actually admitted: a source with no
        # admitted passage is "not represented", never "selected passages".
        represented = {a_source for a_source in (by_key_source.get(a["key"]) for a in index_receipt["admitted"]) if a_source}
        indexed = [n for n in indexed if n in represented]
        # A source with no admitted passage (often a small supplement without
        # observations) is added complete if it fits in what is left,
        # smallest first, rather than being left out silently.
        leftover = space - cost - index_receipt["tokens"]
        extra = []
        for n in sorted((n for n in roles if n in manuscripts and n not in whole_names and n not in represented),
                        key=lambda n: budget.count(manuscripts[n])):
            need = budget.count(manuscript_block({n: manuscripts[n]}, refs, extraction_notes, {n: roles[n]})[0])
            if need <= leftover - 64:
                extra.append(n)
                leftover -= need
        if extra:
            whole_names = whole_names + extra
            whole_text, info = manuscript_block({n: manuscripts[n] for n in whole_names}, refs, extraction_notes,
                                                {n: roles[n] for n in whole_names})
        statement = coverage_statement(roles, refs, whole_names, indexed, extraction_notes)
        if budget.count(statement) + (budget.count(whole_text) if whole_text else 0) + index_receipt["tokens"] > space:
            return "", {"mode": mode, "fits": False, "tokens_needed": space + 1,
                        "tokens": 0, "admitted": [], "excluded": index_receipt["excluded"] +
                        [dict(a, reason="coverage_metadata_capacity") for a in index_receipt["admitted"]],
                        "passages_admitted": 0, "passages_excluded": len(index_receipt["excluded"]) + len(index_receipt["admitted"]),
                        "sources_complete": [], "sources_passages_only": [], "sources_not_represented": list(roles),
                        "roles": roles, "source_refs": refs}
        text = statement + whole_text + index_text
        linked = sorted({i for a in index_receipt["admitted"] for i in a["linked"]} |
                        {i for e in entries if e.get("source") in whole_names for i in e["linked"]})
        return text, {
            "mode": mode, "fits": True, "tokens": budget.count(text), "sources_complete": whole_names,
            "sources_passages_only": indexed, "roles": roles, "source_refs": refs, **info,
            "passages_admitted": len(index_receipt["admitted"]), "admitted": index_receipt["admitted"],
            "passages_excluded": len(index_receipt["excluded"]), "excluded": index_receipt["excluded"],
            "observations_linked_to_admitted_passages": linked,
            "observations_linked_to_complete_sources": sorted({i for e in entries if e.get("source") in whole_names for i in e["linked"]}),
            "source_coverage_pages": sorted({(a["manuscript_id"], a["page"]) for a in index_receipt["admitted"]
                                             if a["page"] is not None}, key=str),
            "unresolved_provenance": [a["id"] for a in index_receipt["admitted"]
                                      if a["page"] is None or not a["manuscript_id"]],
            "sources_not_represented": [n for n in roles if n not in whole_names and n not in indexed],
            "absence_scope": ("all supplied documents complete" if set(whole_names) == set(roles) and whole_names else
                              "primary manuscript complete; other documents by selected passages or not represented"
                              if primary in whole_names else
                              ("primary manuscript by selected passages; complete: " + ", ".join(whole_names))
                              if whole_names else "selected passages only; absence cannot be established")}

    modes = ([MODE_WHOLE] if complete_allowed and manuscripts else []) + \
            ([MODE_PRIMARY_WHOLE] if complete_allowed and primary and len(manuscripts) > 1 else []) + [MODE_INDEX]
    attempts = []
    for mode in modes:
        evidence_text, evidence_receipt = build_mode(mode, room)
        attempts.append({"mode": mode, "fits": evidence_receipt["fits"],
                         "tokens": evidence_receipt.get("tokens", evidence_receipt.get("tokens_needed"))})
        if evidence_receipt["fits"]:
            break
    evidence_receipt.update(available_ev, extraction_notes=list(extraction_notes or []), attempts=attempts,
                            complete_text_allowed=complete_allowed,
                            authority=("Availability only: located passages are not support; relevance is a "
                                       "retrieval candidate; support, partial support and contradiction are unresolved."))
    if not evidence_receipt["fits"]:
        evidence_text, evidence_receipt = "", dict(evidence_receipt, tokens=0)
    room -= evidence_receipt.get("tokens", 0)
    room += summary_reserved

    # File-level synthesis: whole verbatim items selected deterministically (never a
    # truncated prefix, never a paraphrase), within its protected share plus any
    # capacity evidence did not use.
    note = ""
    selected, summary_tokens = select_file_summary(units, budget, max(0, room)) if units else (set(), 0)
    if units and len(selected) < len(units):
        note = ("\nApplication context limitation: " + str(len(selected)) + " of " + str(len(units)) +
                " file-level synthesis items are supplied (selected whole by a fixed priority rule); the "
                "omitted items are listed in the application receipt. Omission does not establish manuscript "
                "absence.\n")

    def summary_text(sel: set) -> str:
        return (FILE_SUMMARY_AUTHORITY + render_file_summary(units, sel)) if sel else ""

    summary = summary_text(selected)
    budget.decide(step="file_summary", floor=summary_floor, full_tokens=summary_full_tokens,
                  tokens=summary_tokens, units_included=len(selected), units_total=len(units))

    def build(evidence: str, stats: str, summ: str, lim: str) -> str:
        return (fixed + evidence + stats + lim + _SUMMARY_MARKER + summ + _SUMMARY_END + register + deferred
                + closing)

    user_text = build(evidence_text, stats_text, summary, note)
    result = budget.validate(user_text)
    import copy
    initial_selection = copy.deepcopy(evidence_receipt)
    initial_evidence_hash=hashlib.sha256(evidence_text.encode()).hexdigest()
    initial_prompt_hash=hashlib.sha256(user_text.encode()).hexdigest()
    validation_changes = []
    steps = 0
    while not result["fits"] and steps < 16 + 3 * len(entries):
        steps += 1
        current = evidence_receipt.get("mode")
        lowest = _drop_order(units, selected)[0] if selected else None
        if selected and budget.count(summary) > summary_floor:
            selected = selected - {lowest}
            summary = summary_text(selected)
            note = ("\nApplication context limitation: " + str(len(selected)) + " of " + str(len(units)) +
                    " file-level synthesis items are supplied (selected whole by a fixed priority rule); the "
                    "omitted items are listed in the application receipt. Omission does not establish manuscript "
                    "absence.\n")
            budget.decide(step="validation_reduction", removed="file-level item " + units[lowest]['label'] +
                          " (above protected share)")
        elif current in (MODE_WHOLE, MODE_PRIMARY_WHOLE):
            nxt = MODE_PRIMARY_WHOLE if current == MODE_WHOLE and MODE_PRIMARY_WHOLE in modes else MODE_INDEX
            evidence_text, replacement = build_mode(nxt, max(0, evidence_receipt["tokens"] - 256))
            if not replacement["fits"]:
                evidence_text, replacement = build_mode(MODE_INDEX, max(0, evidence_receipt["tokens"] - 256))
            replacement.update(available_ev, extraction_notes=list(extraction_notes or []), attempts=attempts + [{"mode": replacement["mode"], "after": "final validation"}],
                               complete_text_allowed=complete_allowed, authority=evidence_receipt["authority"])
            evidence_receipt = replacement if replacement["fits"] else dict(replacement, tokens=0)
            if not replacement["fits"]:
                evidence_text = ""
            budget.decide(step="validation_reduction", removed=f"{current} replaced by {evidence_receipt['mode']}")
        elif evidence_receipt.get("admitted"):
            # Remove exactly the recorded final block. Never re-pack unrelated entries.
            from evidence_selection import remove_last
            evidence_text, evidence_receipt, change = remove_last(evidence_text, evidence_receipt, budget)
            validation_changes.append(change)
            budget.decide(step="validation_reduction", removed=change["id"])
        elif selected:
            selected = selected - {lowest}
            summary = summary_text(selected)
            note = ("\nApplication context limitation: " + str(len(selected)) + " of " + str(len(units)) +
                    " file-level synthesis items are supplied (selected whole by a fixed priority rule); the "
                    "omitted items are listed in the application receipt. Omission does not establish manuscript "
                    "absence.\n")
            budget.decide(step="validation_reduction", removed="file-level item " + units[lowest]['label'] +
                          " (within protected share)")
        elif stats_text:
            stats_text = ""
            stats_receipt.update(records_supplied=0, omitted_ids=[r["id"] for r in statistical_records(statistics)],
                                 tokens=0, note="omitted after final validation")
            budget.decide(step="validation_reduction", removed="statistical records")
        else:
            break
        user_text = build(evidence_text, stats_text, summary, note)
        result = budget.validate(user_text)

    # Complete before/after snapshots cover unavoidable whole-source mode changes too.
    initial_by_id = {a["id"]: a for a in initial_selection.get("admitted", [])}
    final_by_id = {a["id"]: a for a in evidence_receipt.get("admitted", [])}
    evidence_receipt["observations_with_clause_candidates"] = sorted({
        i for a in final_by_id.values() for i in a.get("clause_candidate_links", [])})
    evidence_receipt["observations_with_fragment_associations_only"] = sorted(
        {i for a in final_by_id.values() for i in a["linked"]} -
        set(evidence_receipt["observations_with_clause_candidates"]))
    evidence_receipt["unique_fragments_admitted"] = len({a["key"] for a in final_by_id.values()})
    evidence_receipt["literal_excerpts_admitted"] = len(final_by_id)
    evidence_receipt["validation"] = {
        "initial": initial_selection,
        "initial_evidence_sha256": initial_evidence_hash,
        "final_evidence_sha256": hashlib.sha256(evidence_text.encode()).hexdigest(),
        "initial_prompt_sha256": initial_prompt_hash,
        "final_prompt_sha256": hashlib.sha256(user_text.encode()).hexdigest(),
        "changes": validation_changes,
        "added": [final_by_id[i] for i in sorted(final_by_id.keys() - initial_by_id.keys())],
        "removed": [initial_by_id[i] for i in sorted(initial_by_id.keys() - final_by_id.keys())],
        "changed": [{"before": initial_by_id[i], "after": final_by_id[i]}
                    for i in sorted(initial_by_id.keys() & final_by_id.keys())
                    if initial_by_id[i] != final_by_id[i]],
        "sources_complete_before": initial_selection.get("sources_complete", []),
        "sources_complete_after": evidence_receipt.get("sources_complete", []),
        "final_ids": [a["id"] for a in evidence_receipt.get("admitted", [])],
        "mode_changed": initial_selection.get("mode") != evidence_receipt.get("mode"),
    }
    transport["fixed_context_exceeded"] = not result["fits"]
    if result["fits"]:
        tb.note_measured_prompt(user_text, result["prompt_tokens"])
    transport.update(
        register_mode=register_mode,
        file_summaries_original_chars=len(joined_text),
        file_summaries_supplied_chars=sum(len(u['text']) for u in units if u['order'] in selected),
        file_summaries_truncated=len(selected) < len(units),
        file_summary=file_summary_receipt(units, selected, budget.count(summary) if summary else 0,
                                          summary_floor, summary_full_tokens),
        disposition_contract_position="end",
        final_prompt_chars=len(user_text), final_prompt_budget_chars=None,
        final_prompt_estimated_tokens=None if result.get("exact") else result.get("prompt_tokens"),
        final_prompt_actual_tokens=result.get("prompt_tokens") if result.get("exact") else None,
        final_evidence=evidence_receipt, statistical_records=stats_receipt,
        token_budget=budget.receipt(), budget_mode=tb.MODE_TOKENS)
    if len(selected) < len(units):
        transport["warnings"].append("FILE_SUMMARIES_CONTEXT_CAPACITY_EXCEEDED")
        transport["context_materially_limited"] = True
    capacity_exclusions=[e for e in evidence_receipt.get("excluded",[]) if "capacity" in e.get("reason", "")]
    relevance_exclusions=[e for e in evidence_receipt.get("excluded",[]) if "capacity" not in e.get("reason", "")]
    evidence_receipt["capacity_exclusions"]=len(capacity_exclusions)
    evidence_receipt["relevance_exclusions"]=len(relevance_exclusions)
    if capacity_exclusions or not evidence_receipt.get("fits"):
        transport["warnings"].append("SOURCE_EVIDENCE_INDEX_CAPACITY_LIMITED")
        transport["context_materially_limited"] = True
    if relevance_exclusions:
        transport["warnings"].append("SOURCE_EVIDENCE_NO_RELEVANT_COMPLETE_EXCERPT")
    if stats_receipt.get("omitted_ids"):
        transport["warnings"].append("STATISTICAL_RECORDS_CAPACITY_LIMITED")
    transport["warnings"] = list(dict.fromkeys(transport["warnings"]))
    return user_text, transport
