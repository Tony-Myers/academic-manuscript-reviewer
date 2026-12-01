"""Lossless observation transport and model-reported dispositions, without inference.

Records preserve proposals, not validated methodological findings. Existing model
calls may return metadata; structural checks never certify its academic judgement.
"""
from __future__ import annotations
import hashlib
import json
import re
import quote_match as qm

START = '<!-- OBSERVATION_DISPOSITIONS -->'
END = '<!-- END_OBSERVATION_DISPOSITIONS -->'
KINDS = ('Retained', 'Merged', 'VerificationQuestion', 'Excluded', 'Unresolved', 'SupportingEvidence', 'Contextual')


def metadata_tokens(count):
    """Bounded output room for grouped dispositions; no additional model call."""
    return min(8192, 256 + 48 * count) if count else 0


def numerical_tokens(text):
    """Ordered numerical/operator tokens; do not round, erase signs or inequalities."""
    text = re.sub(r'(?m)^\s*(?:[-*+]|\d+[.)])\s+', '', text)
    return [t.text for t in qm.tokens(text) if re.search(r'\d', t.text) or t.text in ('<', '>', '=', '≤', '≥', '±', '%')]


def observations(candidates, chunks, namespace=None):
    import review_pipeline as rp
    result = []
    for c in candidates:
        cid = c['candidate_id']
        chunk_id = c.get('chunk_id')
        chunk = chunks[chunk_id - 1] if isinstance(chunk_id, int) and 0 < chunk_id <= len(chunks) else ''
        retrieval = {}
        passages = rp.select_passages(c['text'], chunk, 1200, diagnostics=retrieval,
                                      require_relevance=False)

        result.append({'id': 'O' + hashlib.sha256(cid.encode()).hexdigest()[:12],
                       'candidate_id': cid, 'original': c['text'],
                       'source': c.get('source_name'), 'chunk': chunk_id,
                       'schema_version': 3, 'short_id': (namespace or '') + 'O' + str(len(result) + 1),
                       'section': c.get('section'),
                       'component_role': component_role(c),
                       'verification_state': 'not_assessed', 'transformations': [],
                       'pages': sorted(set(int(n) for n in re.findall(r'\[Page (\d+)\]', chunk))),
                       'passage_selection': retrieval,
                       'source_passages': [{'page': page, 'source': c.get('source_name'), 'text': body,
                                            'extraction_method': 'originating_text_extraction',
                                            'selection_role': ('relevance_candidate' if retrieval.get('status') == 'passage_selected'
                                                               else 'orientation_only')}
                                           for page, body in passages],
                       'source_scope': 'retrieved passages from originating chunk; not exhaustive whole-file evidence',
                       'numerical_tokens': numerical_tokens(c['text'])})
    if len({o['id'] for o in result}) != len(result):
        raise ValueError('Observation identities must be unique.')
    # Only exact original identity within the same source establishes a link.
    groups = {}
    for o in result:
        signature = (o['source'], tuple(t.text for t in qm.tokens(o['original'])))
        groups.setdefault(signature, []).append(o['id'])
    for o in result:
        signature = (o['source'], tuple(t.text for t in qm.tokens(o['original'])))
        o['related_component_ids'] = [oid for oid in groups[signature] if oid != o['id']]
        o['relationship_basis'] = 'exact original token identity only; no semantic grouping inferred'
    return result


def component_role(candidate):
    """Syntactic origin, not an automatic methodological classification."""
    text = re.sub(r'^\s*(?:[-*+]|\d+[.)])\s+', '', candidate['text']).strip()
    section = (candidate.get('section') or '').lower()
    if re.match(r'(?i)^evidence\s*:', text): return 'supporting_evidence'
    if re.match(r'(?i)^(?:context|background)\s*:', text): return 'contextual_information'
    if 'questions' in section or text.endswith('?'): return 'verification_question'
    if 'table' in section: return 'numerical_observation' if numerical_tokens(text) else 'supporting_evidence'
    return 'interpretation_or_concern'


def instruction(items, stage, budget, admit_evidence=True, compact_locations=False, order=None,
                contract_last=False):
    """Fit transport explicitly. Originals never rewritten; omitted IDs remain pending.

    admit_evidence=False leaves literal evidence to the caller (final_evidence
    supplies whole-manuscript text or a shared index); the register is unchanged.

    contract_last=True (Stage 3A) places the register first and the disposition
    contract (closing_contract) after it, so the required ending is the last
    instruction the model reads; the schema is unchanged. The default keeps the
    previous text byte for byte.
    """
    header = '''\n\nObservation preservation and accounting:
The following are unverified section-level observations, NOT established flaws.
Consider potentially consequential concerns, numerical inconsistencies and methods/results/
conclusions disagreements explicitly before selecting generic issues. Compare the SAME
outcome, contrast, groups, time point, analysis and declared threshold. Different comparisons
need not agree; never substitute a conventional threshold for a declared one.
Missing local evidence does not prove whole-file absence.
Use supplied source passages as evidence; the original observation remains model inference.
Evidence block IDs identify literal text; excerpt=[start,end,full length] signals omitted context. Relevance is not support.
Preserve exact numbers, operators and source references when retaining or merging a point.
Keep distinct unresolved methodological questions. Do not include unsupported/trivial points
just to satisfy accounting. Exclude with a specific reason and resolving evidence where available.
For a worthwhile unresolved matter use a verification question, not a confirmed defect.
After the prose, append exactly one JSON trailer (transport metadata, not an appraisal heading):
''' + START + '''
{"mappings":[{"ids":["O1","O2"],"disposition":"Retained|Merged|VerificationQuestion|SupportingEvidence|Contextual|Excluded|Unresolved","target":"C1","reason":"brief model-reported reason"}]}
''' + END + '''
Use the exact delimiter lines above, not a code fence. Each observation's "id" is a short source-scoped reference
(e.g. D1O1); copy it exactly. References do not change between synthesis stages. Account for EVERY supplied ID exactly once. Group IDs only when the SAME disposition/reason applies.
Retained/Merged/VerificationQuestion/SupportingEvidence require an existing target.
Contextual may name an existing target or null (unbound context, NOT incorporated).
Excluded/Unresolved require null. Never invent a target or assign unsupplied IDs inferred from summaries.
Evidence fragments and contextual notes need not be separate concerns: link them to the relevant target.
A shared topic alone never justifies merging. Preserve distinct questions and comparison details.
Every row requires a specific rationale. A compact row [ids, disposition, target, reason] is equivalent; omit repeated JSON keys if helpful. Exclusion is allowed; a missing mapping is incomplete accounting.
'''
    header += ('File targets count bullets separately within each required section: S1,S2,... strengths; '
               'C1,C2,... concerns; R1,R2,... reporting limits; Q1,Q2,... questions; N1,N2,... synopsis bullets. '
               'One target per bullet including its continuation lines. Do not use global F numbering. '
               'VerificationQuestion requires Q.\n' if stage == 'file' else
               'Final targets count bullets separately: S1,S2,... strengths; C1,C2,... concerns; '
               'P1,P2,... verification questions. No file-stage targets carry over. VerificationQuestion requires P.\n')
    if contract_last:
        head = header.split('After the prose, append exactly one JSON trailer', 1)[0] + 'Observation register (JSON):\n'
        tail = '\n\n' + closing_contract(stage)
    else:
        head, tail = header, ''
    # Source-scoped references stay immutable while stable hashes remain the
    # identity in the full register. Neither reference proves a semantic mapping.
    aliases = short_references(items)
    source_refs = {}
    for n, o in enumerate(items, 1):
        source = o.get('source')
        if source not in source_refs:
            prefix = re.match(r'(D\d+)O\d+$', o.get('short_id') or '')
            source_refs[source] = prefix[1] if prefix else 'D' + str(len(source_refs) + 1)
    if len(set(source_refs.values())) != len(source_refs):
        raise ValueError('Source references must not identify different sources.')
    sources = {ref: source for source, ref in source_refs.items()}
    # Original wording already contains its numbers. Provenance is a compact
    # source/chunk/page tuple; full roles and intermediate decisions stay in
    # the authoritative register, not repeated model instructions.
    compact = [{'id': aliases[o['id']], 'original': o['original'],
                'at': [source_refs[o.get('source')], o.get('chunk'), o.get('pages', [])]}
               for o in items]
    _dump = lambda rows: json.dumps(rows, ensure_ascii=False, separators=(',', ':'))
    if compact_locations:
        # Same IDs, wording and source/chunk/page provenance, stated once per
        # location instead of once per observation.
        def dump(value):
            if isinstance(value, dict) and 'observations' in value:
                locations = {}
                for row in value['observations']:
                    src, chunk, pages = row['at']
                    key = f"{src} chunk {chunk} p.{','.join(map(str, pages)) or '?'}"
                    locations.setdefault(key, []).append(row['id'])
                value = dict(value, locations=locations,
                             observations=[{k: v for k, v in row.items() if k != 'at'} for row in value['observations']])
                value = {k: value[k] for k in ('sources', 'locations', 'observations', 'evidence') if k in value}
            return _dump(value)
    else:
        dump = _dump
    rows, supplied, warnings = [], [], []
    # Identity, original wording and values take precedence over optional context.
    # When all cannot fit, numerically explicit observations go first; this is a
    # transport hint, never a judgement that they are valid or more important.
    # A caller-supplied order (final_evidence: consequential decisions first)
    # replaces the numerical-first hint; it changes which originals are
    # supplied when all cannot fit, never their wording or identity.
    priority = order
    order = list(range(len(items)))
    if len(head) + len(tail) + len(dump(compact)) > budget:
        if priority is not None:
            rank = {oid: n for n, oid in enumerate(priority)}
            order.sort(key=lambda i: rank.get(items[i]['id'], len(rank)))
        else:
            order.sort(key=lambda i: not bool(items[i]['numerical_tokens']))
        warnings.append('OBSERVATION_CONTEXT_CAPACITY_EXCEEDED')
    for i in order:
        row = compact[i]
        if len(head) + len(tail) + len(dump({'sources': sources, 'observations': rows + [row], 'evidence': []})) + 100 <= budget:
            rows.append(dict(row)); supplied.append(items[i]['id'])
    # Evidence admission is bounded with source/chunk coverage and explicit receipts.
    import synthesis_integrity as integrity
    if admit_evidence:
        evidence, admission = integrity.admit_evidence(items, rows, sources, aliases, head + tail, budget)
    else:
        evidence, admission = [], {
            'version': 1, 'superseded': True, 'candidates': [], 'admitted_observation_ids': [],
            'available_observation_ids': [o['id'] for o in items if o.get('source_passages')],
            'missing_evidence_ids': [o['id'] for o in items if not o.get('source_passages')],
            'admitted_passages': 0, 'rejected_candidates': 0,
            'authority': 'Register-level evidence blocks not used; manuscript evidence is supplied separately '
                         'by final_evidence and recorded in its receipt.'}
    for candidate in admission['candidates']:
        if candidate['status'] == 'rejected':
            warnings.append('SOURCE_CONTEXT_OMITTED:' + candidate['observation_id'])
    block = head + dump({'sources': sources, 'observations': rows, 'evidence': evidence}) + tail
    # A too-small budget must never result in an oversized prompt.
    if len(block) > budget:
        block, supplied = '', []
        warnings.append('OBSERVATION_CONTEXT_CAPACITY_EXCEEDED')
    omitted = [o['id'] for o in items if o['id'] not in supplied]
    if omitted and 'OBSERVATION_CONTEXT_CAPACITY_EXCEEDED' not in warnings:
        warnings.append('OBSERVATION_CONTEXT_CAPACITY_EXCEEDED')
    return block, {'supplied_ids': supplied, 'omitted_ids': omitted,
                   'warnings': list(dict.fromkeys(warnings)),
                   'budget_chars': budget, 'used_chars': len(block),
                   'evidence_admission': admission,
                   'required_original_chars': len(head) + len(tail) + len(dump({'sources': sources, 'observations': compact, 'evidence': []})) + 100,
                   'originating_evidence_unavailable_ids': [o['id'] for o in items if not o.get('source_passages')],
                   'context_materially_limited': bool(omitted or admission['rejected_candidates']),
                   'overflow_policy': 'explicit unresolved; no automatic additional model calls',
                   'overflow_groups': [omitted[i:i+32] for i in range(0, len(omitted), 32)],
                   'aliases': {alias: oid for oid, alias in aliases.items()},
                   'contract_position': 'end' if contract_last else 'before_register'}


def closing_contract(stage):
    """The required ending, placed after the register (Stage 3A). Same schema as before."""
    targets = ('File targets: count bullets or numbered items separately within each required section: '
               'S1,S2,... strengths; C1,C2,... concerns; R1,R2,... reporting limits; Q1,Q2,... questions; '
               'N1,N2,... synopsis items. One target per item including its continuation lines. '
               'Do not use global F numbering. VerificationQuestion requires Q.' if stage == 'file' else
               'Final targets: S1,S2,... strengths; C1,C2,... concerns; P1,P2,... verification prompts, each '
               'counted separately. File-level items quoted earlier are not targets: no file-stage target carries '
               'over. VerificationQuestion requires P.')
    return ('Required ending: observation dispositions (transport metadata, not an appraisal heading).\n'
            'A concise appraisal and complete accounting are compatible: most observations are absorbed into a '
            'broader item (Merged, SupportingEvidence), Contextual, Excluded with a reason, or Unresolved; each needs '
            'one row, not its own bullet. After the last item under the final heading write exactly this block and '
            'nothing after it:\n'
            + START + '\n'
            '{"mappings":[{"ids":["D1O1","D1O2"],"disposition":"Merged","target":"C1","reason":"specific reason"}]}\n'
            + END + '\n'
            '- Exact delimiter lines, no code fence. Copy each supplied id exactly. Every supplied ID exactly once; '
            'if unsure use Unresolved with target null, never omit.\n'
            '- Dispositions: Retained, Merged, VerificationQuestion, SupportingEvidence (existing target required); '
            'Contextual (existing target or null = not incorporated); Excluded, Unresolved (null).\n'
            '- Never invent targets or unsupplied IDs. Group IDs only for the same disposition, target and reason; '
            'a shared topic alone never justifies merging. Compact rows [ids, disposition, target, reason] are equivalent.\n'
            '- ' + targets + '\n')


def short_references(items):
    """Immutable source-scoped short IDs for new registers; legacy fallback only.

    Never renumber an existing short_id when filtering/reordering. Reject any
    ambiguous alias map instead of associating a decision with another source.
    """
    aliases = {o['id']: o.get('short_id') or 'O' + str(n) for n, o in enumerate(items, 1)}
    if len(aliases) != len(items) or len({a.casefold() for a in aliases.values()}) != len(items):
        raise ValueError('Observation IDs and short references must be unique.')
    known = set(aliases)
    if any(a in known and a != oid for oid, a in aliases.items()):
        raise ValueError('Short reference collides with another stable observation ID.')
    return aliases


_NUMBERED_ITEM = re.compile(r'^\s{0,3}\**\d{1,2}[.)]\**\s+\S')
_BULLET_ITEM = re.compile(r'^\s*[-*]\s+\S')


# Stage 3D (A3): an explicit label paragraph, e.g. "**C1.** text", "**C1. Title.** text",
# "C1. text" or "**N1:**". Only the five file-stage section letters followed by a number and
# ".", ":" or ")" qualify, and the letter must be the code of the section the paragraph is
# in; any other bold text is ordinary prose. A near miss is reported, never accepted.
_LABEL_ITEM = re.compile(r'^\s{0,3}(?:\*\*|__)?(?P<letter>[NSCRQ])(?P<number>\d{1,2})[.:)](?=\s|\*\*|__|$)')
_NEAR_MISS_LABEL = re.compile(r'^\s{0,3}(?:\*\*|__)(?:[NSCRQ]\d{1,2}(?:\*\*|__)|[NSCRQ][.:)]|[NSCRQ]\s*\d{1,2}\s+[.:)])')
FILE_SECTIONS = {'file synopsis': 'N', 'strongly supported strengths': 'S',
                 'strongly supported concerns': 'C', 'reporting limits or ambiguities': 'R',
                 'questions raised by this file': 'Q'}
_HEADING = re.compile(r'^\s*#{1,6}\s+(.+?)\s*#*\s*$')


def file_item_layout(lines):
    """Where file-stage items start, shared by target validation, file-summary units and
    therefore the final-synthesis transport (Stage 3D A3: one implementation).

    Per section instance (a heading starts a new instance), item starts are:
      1. top-level bullets, when the instance has any (unchanged behaviour; other lines are
         continuation text, so existing identifiers never change);
      2. otherwise label paragraphs whose letter is the section's code (Stage 3D);
      3. otherwise leading-digit numbered items (Stage 3A).
    Returns (layout, diagnostics); layout has one dict per line with keys heading, section,
    instance, start, label (the written label for a label paragraph, else None)."""
    layout, section, instance = [], 'U', -1
    for line in lines:
        heading = _HEADING.match(line)
        if heading:
            section = FILE_SECTIONS.get(heading[1].strip(' *').lower(), 'U'); instance += 1
        layout.append({'line': line, 'heading': bool(heading), 'section': None if heading else section,
                       'instance': instance, 'start': False, 'label': None})
    bulleted = {e['instance'] for e in layout if not e['heading'] and _BULLET_ITEM.match(e['line'])}
    labelled = {e['instance'] for e in layout
                if not e['heading'] and e['section'] not in (None, 'U')
                and (m := _LABEL_ITEM.match(e['line'])) and m['letter'] == e['section']}
    diagnostics = []
    for e in layout:
        if e['heading']:
            continue
        line, inst = e['line'], e['instance']
        if _BULLET_ITEM.match(line):
            e['start'] = True              # unchanged: a bullet starts an item in any section
            continue
        if e['section'] in (None, 'U'):
            continue
        label = _LABEL_ITEM.match(line)
        if label and label['number'].startswith('0'):
            diagnostics.append({'code': 'MALFORMED_ITEM_LABEL', 'text': line.strip()[:40],
                                'detail': 'zero or zero-padded label rejected; identifiers are not corrected'})
            continue
        if inst in bulleted:
            if label and label['letter'] == e['section']:
                diagnostics.append({'code': 'LABEL_PARAGRAPH_IN_BULLETED_SECTION',
                                    'label': label['letter'] + label['number'],
                                    'detail': 'treated as continuation text; bullets define the items here'})
        elif inst in labelled:
            if label and label['letter'] == e['section']:
                e['start'], e['label'] = True, label['letter'] + str(int(label['number']))
            elif label:
                diagnostics.append({'code': 'ITEM_LABEL_SECTION_MISMATCH',
                                    'label': label['letter'] + label['number'], 'section': e['section'],
                                    'detail': 'not an item: the letter does not match the section'})
        elif _NUMBERED_ITEM.match(line):
            e['start'] = True
        if not e['start'] and _NEAR_MISS_LABEL.match(line):
            diagnostics.append({'code': 'MALFORMED_ITEM_LABEL', 'text': line.strip()[:40],
                                'detail': 'resembles a label but is not one; not accepted as a target'})
    return layout, diagnostics


def _file_spans(report):
    """(section, text, written label or None) for every file-stage item, plus diagnostics."""
    layout, diagnostics = file_item_layout(report.splitlines())
    spans, current, current_section, current_label = [], [], 'U', None
    for e in layout:
        if e['heading'] or e['start']:
            if current: spans.append((current_section, '\n'.join(current).rstrip(), current_label)); current = []
        if e['start']:
            current_section, current_label = e['section'], e['label']
        if e['start'] or current: current.append(e['line'])
    if current: spans.append((current_section, '\n'.join(current).rstrip(), current_label))
    return spans, diagnostics


def file_item_diagnostics(report):
    """Diagnostics from parsing file-stage items (duplicate, missing or malformed labels)."""
    return _file_catalog(report)[2]


def _file_catalog(report):
    spans, diagnostics = _file_spans(report)
    counts, keyed = {}, []
    for section, text, label in spans:
        counts[section] = counts.get(section, 0) + 1
        keyed.append((label or section + str(counts[section]), text, label))
    seen = {}
    for key, _, _ in keyed:
        seen[key] = seen.get(key, 0) + 1
    duplicates = sorted(k for k, n in seen.items() if n > 1)
    for key in duplicates:
        diagnostics.append({'code': 'DUPLICATE_ITEM_LABEL', 'label': key,
                            'detail': 'ambiguous: no item is addressable by this label'})
    by_section = {}
    for key, _, label in keyed:
        if label:
            by_section.setdefault(label[0], []).append(int(label[1:]))
    for section, numbers in by_section.items():
        expected = list(range(1, len(numbers) + 1))
        if sorted(set(numbers)) != expected:
            diagnostics.append({'code': 'NON_CONSECUTIVE_ITEM_LABELS', 'section': section, 'labels': numbers,
                                'detail': 'labels are used as written; missing numbers are not inferred'})
    canonical, legacy = {}, {}
    for n, (key, text, _) in enumerate(keyed, 1):
        if key in duplicates:
            continue
        canonical[key] = text
        legacy['F' + str(n)] = key
    return canonical, legacy, diagnostics


def target_catalog(report, stage):
    """Addressable targets of a report.

    File stage: one target per item of each required section, as found by
    file_item_layout(): top-level bullets; otherwise explicit label paragraphs
    such as "**C1.**" (Stage 3D; addressed by the label as written, duplicates
    are ambiguous and not addressable); otherwise numbered items (Stage 3A).
    Sections that contain bullets keep their previous behaviour exactly.
    Numbered lines outside the required sections, or indented under a bullet,
    are never targets.
    """
    if stage != 'file':
        import source_verification as sv
        return {i.label: i.text for i in sv.extract_items(report)
                if i.kind in ('strength', 'concern', 'prompt')}, {}
    canonical, legacy, _ = _file_catalog(report)
    return canonical, legacy


def targets(report, stage):
    return target_catalog(report, stage)[0]


def _target_reference(value, available, legacy):
    if not isinstance(value, str): return value
    ref = value.strip().upper()
    return ref if ref in available else legacy.get(ref, ref)


def _identifier(raw_id, known, aliases):
    if raw_id in known: return raw_id
    if raw_id in aliases: return aliases[raw_id]
    folded = [oid for alias, oid in aliases.items() if alias.casefold() == raw_id.strip().casefold()]
    return folded[0] if len(set(folded)) == 1 else None


def _cited_observations(text):
    refs = re.findall(r'\((?:O\d+|D\d+O\d+)(?:\s*,\s*(?:O\d+|D\d+O\d+))*\)', text)
    return set(re.findall(r'D\d+O\d+|O\d+', ' '.join(refs)))


class _DuplicateKey(ValueError):
    pass


def _unique(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise _DuplicateKey('duplicate JSON key')
        d[k] = v
    return d


_UNDELIMITED = re.compile(r'\{\s*"mappings"\s*:')
_WRAPPER_BEFORE = re.compile(r'(?:\n|^)[ \t]*(?:```[ \t]*)?(?:json)?[ \t]*\n?[ \t]*$', re.I)


def _locate_trailer(output):
    """(body, raw JSON text or None, notes, errors).

    The delimited form is the contract. A model that omits the delimiters but
    ends its output with one JSON object whose only key is "mappings" (bare, in
    a code fence, or after a stray "json" tag left by fence removal) supplied
    the same data in a different wrapper: it is decoded, the deviation is
    recorded, and it is removed from the prose so that metadata never reaches
    a later prompt or the report. Anything else is not guessed at."""
    if START in output:
        body, tail = output.split(START, 1)
        if output.count(START) != 1 or tail.count(END) != 1:
            return body, tail if output.count(START) == 1 and END not in tail else None, [], ['MALFORMED_DISPOSITIONS:incomplete or duplicate trailer']
        raw, after = tail.split(END)
        if after.strip():
            return body, None, [], ['MALFORMED_DISPOSITIONS:text after trailer']
        return body, raw, [], []
    matches = list(_UNDELIMITED.finditer(output))
    if not matches:
        return output, None, [], ['MISSING_DISPOSITION_TRAILER']
    start = matches[-1].start()
    prefix = _WRAPPER_BEFORE.search(output[:start])
    cut = prefix.start() if prefix else start
    try:
        value, end = json.JSONDecoder(object_pairs_hook=_unique).raw_decode(output, start)
    except ValueError as exc:
        # Strip the broken metadata only when no report section follows it.
        if re.search(r'(?m)^#{1,6}\s', output[start:]):
            return output, None, [], ['MALFORMED_DISPOSITIONS:undelimited JSON could not be decoded']
        return output[:cut], None, ['DISPOSITION_DELIMITERS_MISSING'], ['MALFORMED_DISPOSITIONS:' + str(exc)]
    if output[end:].strip().strip('`').strip():
        return output, None, [], ['MISSING_DISPOSITION_TRAILER']
    return output[:cut], json.dumps(value), ['DISPOSITION_DELIMITERS_MISSING'], []


def meaningful_words(text):
    stop = {'the', 'a', 'an', 'of', 'in', 'to', 'and', 'or', 'is', 'was', 'were', 'be',
            'for', 'with', 'this', 'that', 'concern', 'check', 'evidence', 'why', 'it', 'matters'}
    return {t.text for t in qm.tokens(text) if re.search(r'[^\W\d_]', t.text) and t.text not in stop}


_ROW_KEYS = ('ids', 'disposition', 'target', 'reason')
_ROW_START = re.compile(r'\{\s*"(?:ids|disposition|target|reason)"\s*:')
_ROW_KEY = re.compile(r'"(ids|disposition|target|reason)"\s*:')


def _row_segments(raw):
    """Candidate row texts of a {"mappings": [...]} array that did not decode as a whole.

    A row starts at "{" followed by one of the four schema keys, where the previous
    non-space character is "[" or ",". Text between two starts is one candidate row.
    A boundary inside free text can only split a row into pieces that then fail to
    decode, so it can cause a rejection, never an acceptance."""
    prefix = re.match(r'\s*\{\s*"mappings"\s*:\s*\[', raw)
    if not prefix:
        return None
    starts = []
    for found in _ROW_START.finditer(raw, prefix.end()):
        j = found.start() - 1
        while j >= 0 and raw[j].isspace():
            j -= 1
        if j >= 0 and raw[j] in '[,':
            starts.append(found.start())
    segments = []
    for i, begin in enumerate(starts):
        stop = starts[i + 1] if i + 1 < len(starts) else len(raw)
        text = raw[begin:stop].rstrip()
        if i + 1 < len(starts):
            text = text[:-1].rstrip() if text.endswith(',') else text
        else:
            text = re.sub(r'\]\s*\}\s*$', '', text).rstrip()
        segments.append((begin, text))
    return segments


def _row_by_schema(text):
    """Decode one row whose JSON is invalid, using the known schema; (row, None) or (None, reason).

    Field boundaries come from the four keys, each of which must occur exactly once at
    row level. "ids", "disposition" and "target" must decode exactly as JSON: their
    meaning is never repaired. Only the free-text "reason" may be read as the text
    between its outer quotation marks when it contains unescaped inner quotation marks."""
    t = text.strip()
    if not (t.startswith('{') and t.endswith('}')):
        return None, 'unterminated row'
    keys = list(_ROW_KEY.finditer(t))
    if sorted(k.group(1) for k in keys) != sorted(_ROW_KEYS):
        return None, 'row keys missing, repeated or ambiguous'
    for k in keys:
        j = k.start() - 1
        while j >= 0 and t[j].isspace():
            j -= 1
        if j < 0 or t[j] not in '{,':
            return None, 'a key does not start a field at row level'
    values, repaired = {}, False
    for i, k in enumerate(keys):
        stop = keys[i + 1].start() if i + 1 < len(keys) else len(t) - 1
        value = t[k.end():stop].strip()
        if i + 1 < len(keys):
            if not value.endswith(','):
                return None, f'no separator after field {k.group(1)}'
            value = value[:-1].rstrip()
        name = k.group(1)
        try:
            values[name] = json.loads(value)
            continue
        except ValueError:
            if name != 'reason':
                return None, f'field {name} is not valid JSON'
        if len(value) < 2 or not (value.startswith('"') and value.endswith('"')):
            return None, 'reason is not a quoted string'
        try:
            values[name] = json.loads('"' + re.sub(r'(?<!\\)"', r'\\"', value[1:-1]) + '"')
        except ValueError:
            return None, 'reason could not be read'
        repaired = True
    ids = values['ids']
    if not (isinstance(ids, str) or (isinstance(ids, list) and all(isinstance(x, str) for x in ids))):
        return None, 'ids are not strings'
    if not isinstance(values['disposition'], str) or not (values['target'] is None or isinstance(values['target'], str)) \
            or not isinstance(values['reason'], str):
        return None, 'field types do not match the schema'
    return {key: values[key] for key in _ROW_KEYS}, ('reason_unescaped_quotation_marks' if repaired else 'schema_fields')


def recover_rows(raw):
    """Recover every independently decodable row of a malformed disposition array (Stage 3D A2).

    Replaces prefix-only recovery, which discarded every row after the first malformed
    one. Each candidate row is decoded on its own: first as strict JSON, then (if that
    fails) by the schema rule in _row_by_schema. Rows that cannot be recovered
    unambiguously are rejected and listed with their raw text. Nothing is invented:
    identifiers, dispositions and targets are taken only from rows that decode, and the
    recovered rows go through exactly the same validation as any other row (unknown
    identifiers, invalid targets, duplicates and contradictions stay unresolved).
    Returns (rows, receipt)."""
    segments = _row_segments(raw)
    receipt = {'method': 'independent_row_recovery', 'version': 1, 'rows_found': 0,
               'recovered_strict': 0, 'recovered_by_schema': 0, 'rows': [], 'rejected': []}
    if segments is None:
        receipt['rejected'].append({'index': None, 'reason': 'no mappings array', 'raw': raw[:2000]})
        return [], receipt
    rows = []
    for index, (offset, text) in enumerate(segments):
        receipt['rows_found'] += 1
        try:
            row = json.loads(text, object_pairs_hook=_unique)
            how = 'strict' if isinstance(row, dict) else None
        except ValueError:
            row, how = None, None
        if how is None:
            row, why = _row_by_schema(text)
            if row is None:
                receipt['rejected'].append({'index': index, 'offset': offset, 'reason': why, 'raw': text})
                continue
            how = why
            receipt['recovered_by_schema'] += 1
        else:
            receipt['recovered_strict'] += 1
        receipt['rows'].append({'index': index, 'offset': offset, 'decoded': how,
                                'raw': text if how != 'strict' else None})
        rows.append(row)
    return rows, receipt


def complete_prefix_rows(raw):
    """Recover only fully delimited JSON rows before truncation; no regex row guessing."""
    prefix = re.match(r'\s*\{\s*"mappings"\s*:\s*\[', raw)
    if not prefix: return []
    pos, rows = prefix.end(), []
    decoder = json.JSONDecoder(object_pairs_hook=_unique)
    while pos < len(raw):
        pos += len(raw[pos:]) - len(raw[pos:].lstrip())
        try: row, end = decoder.raw_decode(raw, pos)
        except ValueError: break
        if not isinstance(row, dict): break
        rows.append(row)
        pos = end + len(raw[end:]) - len(raw[end:].lstrip())
        if pos >= len(raw) or raw[pos] != ',': break
        pos += 1
    return rows


def split_output(output, items, stage, transport=None, evidence_texts=None):
    """Decode a trailer, never silently treating malformed metadata as exclusion.

    Validation is per observation: an unknown or mistyped ID is reported and
    leaves only that ID unresolved; it does not invalidate the correctly
    identified observations in the same row. IDs are never repaired by
    similarity, and a missing disposition is never inferred.

    evidence_texts: manuscript evidence supplied with the same request (table
    readings, literal passages). Together with each observation's own source
    passages it lets the numerical screen accept a reported value kept in linked
    evidence when the target refers to the same row or table (Stage 3A).
    Model-generated summaries are never used for this purpose."""
    import numerical_preservation as npres
    transport = transport or {'supplied_ids': [o['id'] for o in items], 'warnings': []}
    aliases = transport.get('aliases') or {}
    originals = {o['id']: o for o in items}
    stale_aliases = [alias for alias, oid in aliases.items()
                     if oid not in originals or (originals[oid].get('short_id')
                     and alias != originals[oid]['short_id'])]
    aliases = {alias: oid for alias, oid in aliases.items() if alias not in stale_aliases}
    body, mappings, errors, notes, raw = output, [], [], [], None
    row_recovery = None
    try:
        body, raw, notes, errors = _locate_trailer(output)
        if raw is not None:
            try:
                value = json.loads(raw, object_pairs_hook=_unique)
            except ValueError:
                # Stage 3D (A2): every independently decodable row, not only the prefix.
                mappings, row_recovery = recover_rows(raw)
                if not mappings: raise
                value = {'mappings': mappings}
                errors.append('MALFORMED_DISPOSITIONS:partial array; rows recovered independently '
                              f'({len(mappings)} of {row_recovery["rows_found"]} row(s); '
                              f'{len(row_recovery["rejected"])} rejected)')
                if row_recovery['recovered_by_schema']:
                    notes.append('ROW_RECOVERED_BY_SCHEMA')
            if not isinstance(value, dict) or set(value) != {'mappings'} or not isinstance(value['mappings'], list):
                raise ValueError('invalid disposition object')
            mappings = value['mappings']
    except (ValueError, TypeError) as exc:
        mappings = []
        errors.append('MALFORMED_DISPOSITIONS:' + str(exc))
    except Exception as exc:  # noqa: BLE001 - an application defect, not model output
        body, mappings = output, []
        errors.append('APPLICATION_PARSER_ERROR:' + type(exc).__name__)
    if stale_aliases: errors.append('STALE_OR_AMBIGUOUS_ALIAS_MAP')
    body = body.rstrip()
    available, legacy_targets = target_catalog(body, stage)
    item_diagnostics = file_item_diagnostics(body) if stage == 'file' else []
    known = {o['id'] for o in items}
    supplied = set(transport['supplied_ids'])
    by_id = {cid: [] for cid in known}
    row_errors, unknown_ids, invalid_rows = [], [], 0
    for row in mappings:
        problems = []
        if isinstance(row, list) and len(row) == 4:
            row = dict(zip(('ids', 'disposition', 'target', 'reason'), row))
            notes.append('COMPACT_ROW_DECODED')
        if not isinstance(row, dict) or not {'ids', 'disposition', 'target', 'reason'}.issubset(row):
            row_errors.append('INVALID_MAPPING_FIELDS'); invalid_rows += 1; continue
        reported = row
        row = dict(row)
        ids = row['ids']
        if isinstance(ids, str): ids = [ids]
        if not isinstance(ids, list) or not ids or any(not isinstance(i, str) for i in ids):
            row_errors.append('INVALID_OBSERVATION_IDS'); invalid_rows += 1; continue
        raw_kind = row['disposition']
        kind = next((k for k in KINDS if isinstance(raw_kind, str) and k.casefold() == raw_kind.strip().casefold()), raw_kind)
        target = _target_reference(row['target'], available, legacy_targets)
        reason = row['reason']
        row.update(disposition=kind, target=target, ids=ids, _reported=reported)
        if target != reported['target'] or kind != raw_kind or ids != reported['ids']:
            notes.append('HARMLESS_FORMATTING_OR_LEGACY_TARGET_NORMALIZED')
        if kind not in KINDS: problems.append('INVALID_DISPOSITION')
        if not isinstance(reason, str) or not reason.strip(): problems.append('REASON_REQUIRED')
        if kind in ('Retained', 'Merged', 'VerificationQuestion', 'SupportingEvidence') or (kind == 'Contextual' and target is not None):
            if not isinstance(target, str) or target not in available: problems.append('INVALID_TARGET')
            elif kind == 'VerificationQuestion' and not target.startswith('Q' if stage == 'file' else 'P'):
                problems.append('QUESTION_REQUIRES_QUESTION_TARGET')
        elif target is not None: problems.append('UNEXPECTED_TARGET')
        if problems: invalid_rows += 1
        row_errors.extend(problems)
        for raw_id in ids:
            cid = _identifier(raw_id, known, aliases)
            if cid not in known:
                unknown_ids.append(raw_id)
                row_errors.append('UNKNOWN_OBSERVATION_ID')
                continue
            own = [] if cid in supplied else ['UNSUPPLIED_OBSERVATION_REPORTED']
            by_id[cid].append((row, problems + own))
    records = []
    for o in items:
        matches = by_id[o['id']]
        problems = list(errors) if not matches else []
        if o['id'] not in supplied: problems.append('NOT_SUPPLIED_CONTEXT_LIMIT')
        if len(matches) != 1: problems.append('MISSING_OR_DUPLICATE_DISPOSITION')
        for _, p in matches: problems.extend(p)
        row = matches[0][0] if len(matches) == 1 else None
        structural_valid = not problems
        linked_values = npres.evidence_values(
            o['original'], [p.get('text', '') for p in o.get('source_passages') or []] + list(evidence_texts or []))
        numerical = None
        if row and row['disposition'] in ('Retained', 'Merged', 'VerificationQuestion', 'SupportingEvidence', 'Contextual') and isinstance(row['target'], str) and row['target'] in available:
            numerical = npres.check(o['original'], available[row['target']], linked_values)
            problems.extend(p for p in numerical['problems'] if p not in problems)
        semantic = 'not_assessed'
        if row and isinstance(row.get('target'), str) and row['target'] in available:
            original_words = meaningful_words(o['original'])
            target_words = meaningful_words(available[row['target']])
            semantic = 'requires_semantic_review'
            cited = _cited_observations(available[row['target']])
            own_aliases = {alias for alias, oid in aliases.items() if oid == o['id']}
            own_aliases.add(o.get('short_id') or '')
            if row['disposition'] == 'Retained' and cited and not own_aliases.intersection(cited):
                problems.append('TARGET_CITES_OTHER_OBSERVATIONS')
            if original_words and not original_words.intersection(target_words):
                problems.append('MAPPING_RELATIONSHIP_NOT_ESTABLISHED')
            elif can_absorb(o['original'], available[row['target']]):
                semantic = 'exact_content_identity; methodological inference not assessed'
        if row and row['disposition'] == 'Contextual' and row['target'] is None:
            semantic = 'unbound_context; not incorporated into appraisal'
        # Separate structural identity from limited semantic negative witnesses.
        import synthesis_integrity as integrity
        compatibility = integrity.semantic_compatibility(o['original'], available[row['target']]) if row and isinstance(row.get('target'), str) and row['target'] in available else {
            'state': 'unresolved', 'relationship': 'not_established',
            'reason': 'No valid target relationship supplied.', 'support_state': 'unresolved',
            'methodological_assessment': 'not_assessed'}
        if compatibility['state'] == 'incompatible':
            problems.append('SEMANTIC_RELATIONSHIP_NOT_ESTABLISHED')
        valid = not problems
        records.append({'id': o['id'], 'original': o['original'], 'candidate_id': o['candidate_id'],
                        'source': o['source'], 'chunk': o['chunk'], 'pages': o['pages'],
                        'section': o.get('section'),
                        'supplied': o['id'] in supplied,
                        'numerical_validation': numerical,
                        'numerical_linked_evidence_values': linked_values,
                        'disposition': row['disposition'] if valid else 'Unresolved',
                        'target': row['target'] if valid else None,
                        'reason': row['reason'] if valid else None,
                        'target_text': available.get(row['target']) if valid else None,
                        'complete': valid, 'problems': problems,
                        'structural_validation': 'valid' if structural_valid else 'invalid',
                        'semantic_compatibility': compatibility,
                        'binding_version': 2,
                        'target_id': integrity.target_identity(stage, row['target'], available[row['target']]) if row and isinstance(row.get('target'), str) and row['target'] in available else None,
                        'proposed_target': row.get('target') if row else None,
                        'proposed_target_text': available.get(row.get('target')) if row and isinstance(row.get('target'), str) else None,
                        'reported_mapping': row.get('_reported', row) if row else None,
                        'proposed_mappings': [m.get('_reported', m) for m, _ in matches],
                        'incorporated': valid and bool(row.get('target')) and semantic.startswith('exact_content_identity'),
                        'binding_status': 'provisional' if valid and row.get('target') else 'unbound',
                        'short_id': o.get('short_id'), 'academic_validity': 'not independently verified',
                        'semantic_validation': semantic,
                        'target_cited_observation_ids': sorted(_cited_observations(available.get(row['target'], ''))) if row and isinstance(row.get('target'), str) else [],
                        'component_role': o.get('component_role'),
                        'source_passages': o.get('source_passages', []),
                        'numerical_tokens': o.get('numerical_tokens', []),
                        'transformations': list(o.get('transformations') or []) + [
                            {'stage': stage, 'proposed_mapping': row.get('_reported', row) if row else None, 'accepted_structurally': valid,
                             'semantic_validation': semantic}],
                        'source_authentication': 'not_checked',
                        'evidence_relationship': 'relationship_not_established',
                        'methodological_assessment': 'not_assessed'})
    parsed = not any(e.startswith(('MISSING_DISPOSITION_TRAILER', 'MALFORMED_DISPOSITIONS', 'APPLICATION_PARSER_ERROR'))
                     for e in errors)
    sources = {
        # Model non-compliance with the requested metadata.
        'model_metadata_absent': int(any(e == 'MISSING_DISPOSITION_TRAILER' for e in errors)),
        'model_malformed_metadata': int(any(e.startswith('MALFORMED_DISPOSITIONS') for e in errors)),
        'model_delimiters_missing_but_decoded': int('DISPOSITION_DELIMITERS_MISSING' in notes and parsed),
        'model_unknown_ids': len(unknown_ids),
        'model_invalid_rows': invalid_rows,
        'model_mapping_rows': len(mappings),
        'observation_outcomes': len(records),
        'observations_with_invalid_or_unsupplied_rows': sum(1 for o in items if any(p for _, ps in by_id[o['id']] for p in ps)),
        'target_citation_conflicts': sum('TARGET_CITES_OTHER_OBSERVATIONS' in r['problems'] for r in records),
        'model_duplicate_dispositions': sum(1 for o in items if len(by_id[o['id']]) > 1) if parsed else 0,
        'model_omitted_observations': sum(1 for o in items if o['id'] in supplied and not by_id[o['id']]) if parsed else 0,
        # Information carried into a target, checked mechanically.
        'mapping_relationship_not_established': sum(1 for r in records if 'MAPPING_RELATIONSHIP_NOT_ESTABLISHED' in r['problems']),
        'numerical_details_not_in_target': sum(1 for r in records if 'NUMERICAL_DETAILS_NOT_PRESERVED_IN_TARGET' in r['problems']),
        'numerical_contradictions_in_target': sum(1 for r in records if any(p in r['problems'] for p in (
            'NUMERICAL_VALUE_CHANGED_IN_TARGET', 'NUMERICAL_RELATION_REVERSED_IN_TARGET',
            'CONDITIONAL_QUALIFICATION_LOST_IN_TARGET'))),
        # Application-side causes.
        'application_context_limit': sum(1 for o in items if o['id'] not in supplied),
        'application_parser_error': int(any(e.startswith('APPLICATION_PARSER_ERROR') for e in errors)),
        'semantic_relationship_rejected': sum('SEMANTIC_RELATIONSHIP_NOT_ESTABLISHED' in r['problems'] for r in records),
    }
    diagnostics = disposition_diagnostics(items, mappings, transport, records, errors)
    sources['model_omitted_observations'] = sum(
        'never_mentioned' in d['states'] and d['id'] in supplied
        for d in diagnostics['observations'])
    sources['model_mentions_in_malformed_rows'] = diagnostics['counts']['mentioned_in_malformed_disposition']
    unbound = [key for key in available if not any(r['complete'] and r['target'] == key for r in records)]
    return body, {'schema_version': 3, 'diagnostics_version': 1,
                  'semantic_safeguard_version': 1,
                  'disposition_diagnostics': diagnostics, 'raw_disposition_metadata': raw,
                  'unbound_output_targets': unbound,
                  'target_components': {key: [{'id': rec['id'], 'role': rec.get('component_role'),
                        'proposed_use': rec['disposition'], 'semantic_validation': rec['semantic_validation']}
                      for rec in records if rec['complete'] and rec['target'] == key] for key in available},
                  'semantic_review_required_ids': [rec['id'] for rec in records
                        if rec['semantic_validation'] == 'requires_semantic_review'], 'stage': stage, 'observations': items, 'records': records,
                  'model_mappings': mappings,
                  'row_recovery': row_recovery,
                  'target_parse_diagnostics': item_diagnostics,
                  'transport': transport, 'errors': list(dict.fromkeys(errors + row_errors)),
                  'unknown_ids': unknown_ids, 'format_notes': list(dict.fromkeys(notes)), 'failure_sources': sources,
                  'complete': not errors and not row_errors and all(r['complete'] for r in records)}


_SOURCE_TEXT = {
    'model_metadata_absent': 'the model returned no disposition metadata',
    'model_malformed_metadata': 'the model returned disposition metadata that could not be decoded',
    'model_unknown_ids': 'ID(s) reported by the model that match no supplied observation (not repaired)',
    'model_invalid_rows': 'distinct disposition row(s) with an invalid disposition, target or reason (overlaps observation-level failures)',
    'target_citation_conflicts': 'mapping(s) whose target explicitly cites other observations; relationship unresolved',
    'model_duplicate_dispositions': 'observation(s) given more than one disposition',
    'model_omitted_observations': 'supplied observation(s) never mentioned in decoded disposition rows',
    'model_mentions_in_malformed_rows': 'observation(s) mentioned in malformed disposition rows (not absent)',
    'mapping_relationship_not_established': 'observation mapping(s) without an established relationship (no shared substantive word)',
    'numerical_details_not_in_target': "observation(s) whose essential reported values are absent from the reported target (incidental numbers and model arithmetic excepted)",
    'numerical_contradictions_in_target': "observation(s) whose target changes a value, reverses an inequality or states a conditional reconstruction as an established error",
    'application_context_limit': 'observation(s) not supplied because of the context limit',
    'application_parser_error': 'an internal parser error (application defect)',
    'semantic_relationship_rejected': 'proposed relationship(s) failed a narrow semantic negative screen; no replacement disposition inferred',
}


def failure_summary(record):
    """One line separating model non-compliance from application causes."""
    sources = record.get('failure_sources') or {}
    parts = [f"{sources[k]} {text}" if k not in ('model_metadata_absent', 'model_malformed_metadata',
             'application_parser_error') else text
             for k, text in _SOURCE_TEXT.items() if sources.get(k)]
    if sources.get('model_delimiters_missing_but_decoded'):
        parts.append('the model omitted the requested delimiters; its JSON was decoded and validated as usual')
    return '; '.join(parts)


def accounting_categories(record, candidate_accounting=None):
    """Stage 3D (A4): the six quantities that must not be conflated.

    supplied            observations sent to this stage's model call
    dispositioned       observations named in at least one decoded disposition row
    valid               dispositions that passed the structural, identifier, target and
                        screening checks (validity is not correctness)
    substantively_justified
                        never established by the application: None, with a note
    without_lexical_counterpart
                        candidate observations sharing too little wording with the final
                        appraisal (word overlap only; not omission); None when unknown
    unresolved          observations without a valid disposition, each with its original
                        wording and provenance
    Works on historical records (missing fields are treated as unknown, not as zero)."""
    rows = record.get('records') or []
    unresolved = [r for r in rows if not r.get('complete')]
    lexical = (candidate_accounting or {}).get('not_carried_forward') if isinstance(candidate_accounting, dict) else None
    recovery = record.get('row_recovery') or {}
    return {
        'stage': record.get('stage'),
        'observations': len(rows),
        'supplied': sum(1 for r in rows if r.get('supplied', True)),
        'dispositioned': sum(1 for r in rows if r.get('proposed_mappings')),
        'valid': sum(1 for r in rows if r.get('complete')),
        'substantively_justified': None,
        'substantively_justified_note': ('not assessed by the application; a valid disposition is not '
                                         'evidence that a merge, exclusion or context decision is '
                                         'methodologically correct'),
        'without_lexical_counterpart': lexical,
        'unresolved': len(unresolved),
        'unresolved_items': [{'id': r.get('id'), 'short_id': r.get('short_id'), 'original': r.get('original'),
                              'source': r.get('source'), 'chunk': r.get('chunk'), 'pages': r.get('pages'),
                              'problems': r.get('problems', [])} for r in unresolved],
        'rows_decoded_independently': len(recovery.get('rows') or []) if recovery else None,
        'rows_read_by_schema_rule': recovery.get('recovered_by_schema') if recovery else None,
        'rows_rejected': len(recovery.get('rejected') or []) if recovery else None,
    }


def accounting_summary_lines(record):
    """Plain statement of what the accounting does and does not establish (Stage 3D A4)."""
    c = accounting_categories(record)
    lines = [f"**Accounting summary ({c['stage']} stage).** Observations supplied to this stage: "
             f"{c['supplied']} of {c['observations']}. Named in a decoded disposition row: {c['dispositioned']}. "
             f"Valid dispositions (structure, identifiers, targets and screening checks passed): {c['valid']}. "
             f"Substantively justified: not assessed by the application; a valid disposition is not evidence "
             f"that the decision is methodologically correct. Unresolved: {c['unresolved']} (listed below with "
             f"their original wording and provenance; no disposition was inferred for them).", '']
    if c['rows_decoded_independently'] is not None:
        lines += [f"Disposition metadata was malformed: {c['rows_decoded_independently']} row(s) were decoded "
                  f"independently ({c['rows_read_by_schema_rule']} read by the schema rule because a free-text "
                  f"reason contained unescaped quotation marks; identifiers, dispositions and targets were not "
                  f"altered) and {c['rows_rejected']} row(s) could not be recovered unambiguously.", '']
    notes = record.get('target_parse_diagnostics') or []
    if notes:
        lines += ['Target parsing notes: ' + '; '.join(
            f"{n.get('code')} {n.get('label') or n.get('section') or n.get('text') or ''}".strip() for n in notes) + '.', '']
    return lines


def render_record(record):
    """Markdown inside the existing audit section; no new persisted file format."""
    def cell(s): return str(s if s is not None else '').replace('|', '\\|').replace('\n', ' ')
    lines = ['### Observation dispositions — ' + record['stage'], '',
             'Model-reported choices; identity/structure checked, semantic relationships and academic validity require review. Component roles describe origin, not importance.', '']
    if not record['complete']:
        lines += ['**Incomplete observation accounting:** missing, malformed or unresolvable dispositions require inspection; no automatic inclusion or exclusion was inferred.', '']
    lines += accounting_summary_lines(record)
    if record.get('semantic_review_required_ids'):
        lines += ['Semantic review remains required for ' + str(len(record['semantic_review_required_ids'])) + ' proposed mapping(s); complete structural accounting does not establish a valid merge or conclusion.', '']
    summary = failure_summary(record)
    if summary:
        lines += ['Causes recorded: ' + cell(summary) + '.', '']
    if record.get('unbound_output_targets'):
        lines += ['Output targets without a valid observation binding (not established as unsupported): ' + ', '.join(record['unbound_output_targets']), '']
    coverage = record.get('transport', {})
    if coverage.get('originating_evidence_unavailable_ids'):
        lines += ['Originating retrieved manuscript passages unavailable for ' +
                  str(len(coverage['originating_evidence_unavailable_ids'])) +
                  ' observation(s). Tables or other supplied sources may still provide evidence; absence here is not manuscript absence.', '']
    if coverage.get('warnings'):
        lines += ['Context warnings: ' + ', '.join(map(cell, record['transport']['warnings'])), '']
    lines += ['| ID / source | Original observation | Disposition / target | Reason / problems |', '| --- | --- | --- | --- |']
    for row in record['records']:
        lines.append('| ' + ' | '.join(map(cell, [row['id'] + ' / ' + str(row['source']) + ' chunk ' + str(row['chunk'])
                     + (' p. ' + ', '.join(map(str, row['pages'])) if row.get('pages') else ''),
                     row['original'], row['disposition'] + ' / ' + str(row.get('final_targets', row['target']) or ''), (row['reason'] or ', '.join(row['problems'])) + '; semantic: ' + row.get('semantic_validation', 'not assessed')])) + ' |')
    return '\n'.join(lines) + '\n'


def finalise(records, report, verification=None):
    """Resolve host item lineage independently of semantic/quotation validation.

    Legacy rows remain readable via strict same-label formatting identity. No
    saved record is migrated and no contradictory explicit ID is overridden.
    """
    import source_verification as sv
    import synthesis_integrity as integrity
    current = {i.label: i for i in sv.extract_items(report)}
    lineage = getattr(verification, 'target_bindings', {}) if verification is not None else {}
    if not lineage and verification is not None:
        lineage = integrity.verification_bindings(verification.items, verification.decisions)
    result = []
    for record in records:
        copied = dict(record, records=[dict(r) for r in record['records']])
        for row in copied['records']:
            text = row.get('target_text') or row.get('proposed_target_text')
            ref = row.get('target') or row.get('proposed_target')
            if not text or not ref:
                continue
            identity = integrity.target_identity('final', ref, text)
            explicit = row.get('target_id')
            matches, basis = [], 'identity not established'
            if explicit and explicit != identity:
                basis = 'contradictory explicit target identity'
            elif identity in lineage:
                binding = lineage[identity]
                if binding['source_target'] == ref:
                    matches = [label for label in binding['final_targets'] if label in current]
                    basis = binding['basis']
            elif ref in current:
                # Legacy/no-verifier path: full token identity or prefix with
                # appended host annotations, never similar quoted wording.
                original = integrity.claim_signature(text)
                rendered = integrity.claim_signature(current[ref].text)
                if original and rendered[:len(original)] == original:
                    matches = [ref]
                    basis = 'same explicit label and complete formatting-normalised content'
            row['target_id'] = explicit or identity
            row['final_targets'] = matches
            row['identity_binding'] = {'version':2, 'valid':len(matches)==1,
                                       'target_id':row['target_id'], 'basis':basis}
            if len(matches) != 1:
                row['complete'] = False
                row['problems'] = list(dict.fromkeys(row['problems'] + ['TARGET_NOT_UNIQUELY_PRESERVED_AFTER_VERIFICATION']))
            else:
                # Identity does not establish that a claim survived semantically.
                target = current[matches[0]].text
                check = integrity.semantic_compatibility(row['original'],target)
                row['final_semantic_compatibility'] = check
                if check['state'] == 'incompatible':
                    row['complete'] = False
                    row['problems'] = list(dict.fromkeys(row['problems'] + ['SEMANTIC_RELATIONSHIP_NOT_ESTABLISHED']))
                if 'numerical_linked_evidence_values' in row:
                    import numerical_preservation as npres
                    numerical = npres.check(row['original'], target, row.get('numerical_linked_evidence_values'))
                    row['final_numerical_validation'] = numerical
                    found = numerical['problems']
                else:   # records saved before Stage 3A keep the previous rule
                    found = (['NUMERICAL_DETAILS_NOT_PRESERVED_IN_TARGET']
                             if set(row.get('numerical_tokens',[])) - set(numerical_tokens(target)) else [])
                if found:
                    row['complete'] = False
                    row['problems'] = list(dict.fromkeys(row['problems'] + found))
        copied['binding_version'] = 2
        copied['complete'] = copied['complete'] and all(r['complete'] for r in copied['records'])
        result.append(copied)
    return result


def can_absorb(discarded, retained):
    """Only mechanically demonstrable full-content duplicates can be dropped.

    Paraphrase/semantic merges remain a model/reviewer decision; a lexical title
    overlap is insufficient. Every token, question and reference must survive.
    """
    def signature(text):
        text = re.sub(r'(?m)^\s*\* Found only in a later pass\.\s*$', '', text)
        return [t.text for t in qm.tokens(text) if t.text not in ('*', '#')]
    return bool(signature(discarded)) and signature(discarded) == signature(retained)


def notice(report, message):
    """Place material warnings in the visible appraisal, after its first heading."""
    if not message:
        return report
    heading = re.search(r'(?mi)^#{1,6}\s+(?:Overall synopsis|Major strengths|Directly supported concerns)\s*$', report)
    if heading:
        return report[:heading.end()] + '\n\n' + message.strip() + '\n' + report[heading.end():]
    return message + '\n' + report


def warning(records):
    if records and not all(r['complete'] for r in records):
        text = '> **Incomplete observation accounting:** some section observations lack valid dispositions, compatible consolidations or final bindings. Inspect the observation audit; absence is not exclusion.'
        final = [r for r in records if r.get('stage') == 'final']
        if final:
            record = final[-1]
            total = len(record.get('records') or [])
            unresolved = sum(1 for r in record.get('records') or [] if not r.get('complete'))
            errors = record.get('errors') or []
            if 'MISSING_DISPOSITION_TRAILER' in errors:
                text += (f' The final synthesis returned no disposition metadata: the appraisal is shown as generated '
                         f'and all {total} observations remain unresolved (no disposition was inferred).')
            elif unresolved:
                text += (f' Final accounting: {unresolved} of {total} observations remain unresolved'
                         + (' (disposition metadata was incomplete or malformed).' if any(
                             e.startswith('MALFORMED_DISPOSITIONS') for e in errors) else '.'))
        return text + '\n\n'
    return ''


# Diagnostic schema is additive. Historical stage records are never rewritten;
# exports derive these fields from their saved raw proposals and validations.
def disposition_diagnostics(items, mappings, transport, records, errors=()):
    known = {o['id'] for o in items}
    short_ids = {o['id']: o.get('short_id') for o in items}
    aliases = {alias: oid for alias, oid in (transport.get('aliases') or {}).items()
               if oid in known and (not short_ids[oid] or short_ids[oid] == alias)}
    by_id = {oid: [] for oid in known}
    unattributed = []
    required = {'ids', 'disposition', 'target', 'reason'}
    for index, raw in enumerate(mappings):
        row = dict(zip(('ids', 'disposition', 'target', 'reason'), raw)) if isinstance(raw, list) and len(raw) == 4 else raw
        ids = row.get('ids', []) if isinstance(row, dict) else []
        ids = [ids] if isinstance(ids, str) else ids
        found = set()
        if isinstance(ids, list):
            for value in ids:
                if not isinstance(value, str):
                    continue
                oid = _identifier(value, known, aliases)
                if oid in known:
                    found.add(oid)
                    by_id[oid].append({'row_index': index, 'raw_proposal': raw,
                                      'missing_fields': sorted(required - set(row)),
                                      'malformed_fields': (not required.issubset(row)
                                          or any(not isinstance(i, str) for i in ids))})
        if not found:
            unattributed.append({'row_index': index, 'raw_proposal': raw})
    saved = {rec['id']: rec for rec in records}
    unreadable = any(e.startswith(('MALFORMED_DISPOSITIONS', 'MISSING_DISPOSITION_TRAILER',
                                   'APPLICATION_PARSER_ERROR')) for e in errors)
    outcomes = []
    for observation in items:
        oid = observation['id']; proposals = by_id[oid]; record = saved.get(oid, {})
        problems = record.get('problems', [])
        states = []
        if not proposals:
            states.append('mention_not_determinable' if unreadable else 'never_mentioned')
        if any(p['malformed_fields'] for p in proposals):
            states.append('mentioned_in_malformed_disposition')
        if any(p['missing_fields'] for p in proposals):
            states.append('missing_required_field')
        if len(proposals) > 1 or 'MISSING_OR_DUPLICATE_DISPOSITION' in problems and record.get('proposed_mappings'):
            states.append('duplicate_or_conflicting_disposition')
        for problem, state in [('INVALID_TARGET', 'invalid_target'),
                               ('QUESTION_REQUIRES_QUESTION_TARGET', 'invalid_target'),
                               ('UNEXPECTED_TARGET', 'invalid_target'),
                               ('NUMERICAL_DETAILS_NOT_PRESERVED_IN_TARGET', 'numerical_preservation_failure'),
                               ('NUMERICAL_VALUE_CHANGED_IN_TARGET', 'numerical_contradiction'),
                               ('NUMERICAL_RELATION_REVERSED_IN_TARGET', 'numerical_contradiction'),
                               ('CONDITIONAL_QUALIFICATION_LOST_IN_TARGET', 'numerical_contradiction'),
                               ('MAPPING_RELATIONSHIP_NOT_ESTABLISHED', 'unsupported_target_relationship'),
                               ('TARGET_CITES_OTHER_OBSERVATIONS', 'unsupported_target_relationship'),
                               ('NOT_SUPPLIED_CONTEXT_LIMIT', 'not_supplied_context_limit'),
                               ('REASON_REQUIRED', 'explanation_missing_or_invalid'),
                               ('INVALID_DISPOSITION', 'invalid_disposition_kind')]:
            if problem in problems and state not in states: states.append(state)
        if record.get('complete'):
            states.append('structurally_accepted_disposition')
        outcomes.append({'id': oid, 'states': states, 'proposals': proposals,
                         'saved_validation_problems': list(problems),
                         'substantive_justification': 'not independently established'})
    keys = {state for outcome in outcomes for state in outcome['states']}
    keys.update(('never_mentioned', 'mentioned_in_malformed_disposition'))
    return {'version': 1, 'observations': outcomes, 'unattributed_proposals': unattributed,
            'counts': {key: sum(key in o['states'] for o in outcomes) for key in sorted(keys)},
            'metadata_issues': list(errors),
            'authority': 'Diagnostics only; saved validation decisions are not repaired or promoted.'}


def observation_audit(bundle):
    """Read-only joined export, one primary row per stable observation identity.

    Compatible with historical stage schema 3 and absent older accounting.
    Raw proposals and saved decisions are retained; deriving diagnostics is not
    revalidation, source authentication or independent semantic assessment.
    """
    stages = (bundle or {}).get('observation_accounting') or []
    verification = (bundle or {}).get('verification') or {}
    decisions = {d['label']: d for d in verification.get('dispositions', []) if d.get('label')}
    rows, stage_exports = {}, []
    for index, stage in enumerate(stages):
        originals = stage.get('observations') or stage.get('records') or []
        diagnostics = disposition_diagnostics(originals, stage.get('model_mappings') or [],
            stage.get('transport') or {}, stage.get('records') or [], stage.get('errors') or [])
        diagnostic_by_id = {d['id']: d for d in diagnostics['observations']}
        records = {d['id']: d for d in stage.get('records') or []}
        transport = stage.get('transport') or {}
        stage_exports.append({'stage': stage.get('stage'), 'stage_index': index,
                              'diagnostics': diagnostics,
                              'saved_failure_sources': stage.get('failure_sources') or {},
                              'transport_warnings': transport.get('warnings') or [],
                              'evidence_admission': transport.get('evidence_admission') or {'availability':'not_recorded'},
                              'raw_disposition_metadata': stage.get('raw_disposition_metadata')})
        for original in originals:
            oid = original['id']; rec = records.get(oid, {})
            row = rows.setdefault(oid, {'id': oid, 'short_id': original.get('short_id'),
                'candidate_id': original.get('candidate_id'), 'source': original.get('source'),
                'section': original.get('section'), 'pages': original.get('pages', []),
                'chunk': original.get('chunk'), 'original': original.get('original'),
                'source_passages': original.get('source_passages') or [],
                'passage_selection': original.get('passage_selection') or {'status': 'not_recorded'},
                'supplied_to_file_synthesis': None, 'supplied_to_final_synthesis': None,
                'stages': [], 'linked_final_items': [], 'unresolved_issues': [],
                'source_supported_relationship': 'not independently established'})
            if row['original'] != original.get('original'):
                row.setdefault('conflicting_originals', []).append(original.get('original'))
                row['unresolved_issues'].append('CONFLICTING_ORIGINAL_TEXT_FOR_STABLE_ID')
            supplied = oid in transport['supplied_ids'] if 'supplied_ids' in transport else None
            key = {'file': 'supplied_to_file_synthesis', 'final': 'supplied_to_final_synthesis'}.get(stage.get('stage'))
            if key:
                previous = row[key]
                row[key] = supplied if previous is None else previous and supplied if supplied is not None else previous
            state = diagnostic_by_id.get(oid, {})
            row['stages'].append({'stage': stage.get('stage'), 'stage_index': index, 'supplied': supplied,
                'proposals': state.get('proposals', []),
                'saved_disposition': rec.get('disposition'), 'saved_target': rec.get('target'),
                'saved_structurally_accepted': rec.get('complete'),
                'structural_validation': rec.get('structural_validation', 'not_recorded'),
                'semantic_compatibility': rec.get('semantic_compatibility', {'state':'not_recorded'}),
                'final_semantic_compatibility': rec.get('final_semantic_compatibility', {'state':'not_recorded'}),
                'identity_binding': rec.get('identity_binding', {'version':'legacy','valid':None}),
                'target_id': rec.get('target_id'),
                'diagnostic_states': state.get('states', []),
                'validation_problems': rec.get('problems', []),
                'numerical_preservation': ('failed' if 'NUMERICAL_DETAILS_NOT_PRESERVED_IN_TARGET' in rec.get('problems', [])
                    else 'passed_existing_guard' if rec.get('complete') and rec.get('target') else 'not_established'),
                'target_relationship': rec.get('semantic_validation', 'not_recorded'),
                'rationale': rec.get('reason'),
                'substantive_justification': 'not independently established'})
            row['unresolved_issues'].extend(rec.get('problems') or [])
            if stage.get('stage') == 'final' and rec.get('complete'):
                targets = rec.get('final_targets', [])
                if len(targets) == 1 and targets[0] in decisions:
                    target = targets[0]; decision = decisions[target]
                    if not any(link['id'] == target for link in row['linked_final_items']):
                        row['linked_final_items'].append({'id': target,
                            'basis': 'saved structurally accepted final binding; semantic correctness not established',
                            'text': decision.get('original'),
                            'verification_outcome': decision.get('outcome'), 'verifier_verdict': decision.get('verdict'),
                            'verifier_quote_located': decision.get('quote_located'),
                            'verification_evidence': decision.get('evidence') or [],
                            'methodological_validity': 'not independently assessed'})
    for row in rows.values():
        row['unresolved_issues'] = list(dict.fromkeys(row['unresolved_issues']))
    return {'schema_version': 1, 'availability': 'recorded' if stages else 'not_recorded',
            'authority': 'Model proposals and saved structural validations only. Source support, semantic correctness and exclusion justification are not independently established.',
            'observation_count': len(rows), 'observations': list(rows.values()), 'stages': stage_exports,
            'compatibility': 'Derived at export time; historical records and original results are unchanged.',
            'legacy_candidate_accounting': (bundle or {}).get('candidate_accounting') if not stages else None}


def completeness(records):
    """Presentation only: count the final saved rows without revalidating them."""
    if not records or all(r.get('complete') for r in records):
        return None
    final = [r for r in records if r.get('stage') == 'final']
    rows = (final[-1].get('records') or []) if final else None
    return {'total': len(rows) if rows is not None else None,
            'unresolved': sum(not r.get('complete') for r in rows) if rows is not None else None,
            'earlier_stage_warning': any(not r.get('complete') for r in records if r.get('stage') != 'final')}
