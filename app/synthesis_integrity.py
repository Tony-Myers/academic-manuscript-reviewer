"""Bounded evidence transport and conservative relationship/identity checks.

No inference, persistence, authentication or methodological classification.
"""
import hashlib
import json
import math
import re
import unicodedata
import quote_match as qm


def literal_excerpt(text, question, limit):
    """An exact substring containing complete lines/sentences, never partial cells.

    Long atomic rows or sentences are excluded rather than cut inside a number,
    qualification or clause. An excerpt is contextual evidence, not a full source.
    """
    if len(text) <= limit:
        return text, [0, len(text), len(text)]
    spans = []
    # PDF wraps prose over lines; a physical line is not a sentence. Keep
    # prose between atomic table rows together and never join/rewrite it.
    run_start = 0
    def sentences(start, end):
        body = text[start:end]
        for match in re.finditer(r'.+?(?:[.!?](?=\s+[A-Z“"(]|\s*$)|\n\s*\n|$)', body, re.S):
            left, right = start+match.start(), start+match.end()
            if text[left:right].strip().endswith(('.', '!', '?')) and right-left <= limit:
                spans.append((left,right))
    for line in re.finditer(r'[^\n]+(?:\n|$)', text):
        if any(mark in line.group() for mark in ('±','|','\t')):
            sentences(run_start,line.start())
            if len(line.group()) <= limit:
                spans.append((line.start(),line.end()))
            run_start = line.end()
    sentences(run_start,len(text))
    words = {t.text for t in qm.tokens(question) if len(t.text)>3 and t.text not in {'this','that','from','with','were','there','which','their','could','would','reported','report','table','concern','unclear'}}
    spans.sort(key=lambda s: (-len(words.intersection(t.text for t in qm.tokens(text[s[0]:s[1]]))), s[0]))
    if not spans:
        return None, None
    start, end = spans[0]
    return text[start:end], [start, end, len(text)]


def admit_evidence(items, rows, sources, aliases, header, budget):
    """Pack source-associated relevance candidates with explicit capacity receipts.

    Round-robin across originating source/chunk lanes prevents the first page
    exhausting the entire allowance. Relevance remains distinct from support.
    All costs include JSON metadata and observation-to-passage links.
    """
    dump = lambda es: json.dumps({'sources': sources, 'observations': rows, 'evidence': es}, ensure_ascii=False, separators=(',', ':'))
    initial = len(header) + len(dump([]))
    supplied = {row['id']: row for row in rows}
    lanes = {}
    candidates = []
    for o in items:
        if aliases[o['id']] not in supplied:
            continue
        for index, p in enumerate(o.get('source_passages') or []):
            candidate = {'observation_id': o['id'], 'observation_ref': aliases[o['id']],
                         'source': o.get('source'), 'manuscript_id': o.get('manuscript_id') or p.get('manuscript_id') or next((ref for ref, source in sources.items() if source == o.get('source')), None),
                         'page': p.get('page'), 'source_block_id': p.get('source_block_id') or p.get('block_id') or 'B' + hashlib.sha256(json.dumps([o.get('source'), p.get('page'), p.get('text')], ensure_ascii=False).encode()).hexdigest()[:16],
                         'extraction_method': p.get('extraction_method', p.get('method', 'not_recorded')),
                         'selection_rationale': 'associated relevance candidate; numerical/quotation specificity then source/chunk coverage',
                         'support_state': 'unresolved', 'source_authentication': 'not_independently_checked',
                         'originating_fragment_scope': o.get('source_scope', 'retrieved fragment; whole-source completeness not recorded'),
                         'status': 'pending', 'reason': None}
            candidates.append(candidate)
            lanes.setdefault((o.get('source'), o.get('chunk')), []).append((o, p, candidate))
    def specificity(candidate):
        o, p, _ = candidate
        original = {t.text for t in qm.tokens(o['original'])}
        text_tokens = {t.text for t in qm.tokens(p.get('text',''))}
        values = {t for t in original & text_tokens if re.search(r'\d[.,]\d|^\.\d',t)}
        quoted = bool(re.search(r'[“"].+?[”"]',o['original']))
        # Specific numeric anchors and quotations are admission priorities,
        # not tests of support or a methodological importance classifier.
        return (bool(values), quoted, len({t for t in original & text_tokens if len(t)>5}))
    for lane in lanes.values():
        lane.sort(key=specificity,reverse=True)
    ordered_lanes = sorted(lanes.values(),key=lambda lane:specificity(lane[0]),reverse=True)
    queue = []
    while any(ordered_lanes):
        for lane in ordered_lanes:
            if lane:
                queue.append(lane.pop(0))
    # Bound each new fragment before packing so a single early page cannot
    # consume a small allowance. Leave room for several source/chunk lanes.
    per_passage_cap = max(80, min(1200, (budget-initial)//max(1,min(3,len(lanes))) - 220))
    evidence = []
    for o, p, receipt in queue:
        row = supplied[aliases[o['id']]]
        if p.get('selection_role') == 'orientation_only':
            receipt.update(status='rejected', reason='orientation_only_not_relevant'); continue
        text = p.get('text') or ''
        if not text:
            receipt.update(status='rejected', reason='no_literal_text'); continue
        for cap in sorted({per_passage_cap, min(per_passage_cap,320), min(per_passage_cap,160),80}, reverse=True):
            body, span = literal_excerpt(text, o['original'], cap)
            if body is None:
                continue
            shared = next((e for e in evidence if e['block'] == receipt['source_block_id'] and e['source'] == o.get('source')
                           and e['excerpt'] == span), None)
            entry = shared or {'id': 'E'+str(len(evidence)+1), 'source': o.get('source'), 'page': p.get('page'),
                               'block': receipt['source_block_id'], 'method': receipt['extraction_method'],
                               'excerpt': span, 'text': body}
            old_refs = list(row.get('evidence_refs', []))
            row['evidence_refs'] = list(dict.fromkeys(old_refs + [entry['id']]))
            proposed = evidence if shared else evidence + [entry]
            if len(header) + len(dump(proposed)) <= budget:
                if not shared:
                    evidence.append(entry)
                receipt.update(status='admitted', evidence_id=entry['id'], excerpt=entry['excerpt'],
                               truncated=entry['excerpt'] != [0, len(text), len(text)], reason='relevance_candidate_not_support')
                break
            if old_refs:
                row['evidence_refs'] = old_refs
            else:
                row.pop('evidence_refs', None)
        else:
            receipt.update(status='rejected', reason='capacity_or_no_safe_complete_excerpt')
    used = len(header) + len(dump(evidence))
    admitted_ids = {c['observation_id'] for c in candidates if c['status'] == 'admitted'}
    return evidence, {'version': 1, 'budget_chars': max(0, budget-initial), 'used_chars': used-initial,
                     'estimated_tokens': math.ceil((used-initial)/3.2), 'actual_tokens': None,
                     'token_measurement': 'character estimate only; actual usage requires tokenizer/request receipt',
                     'candidates': candidates, 'available_observation_ids': [o['id'] for o in items if o.get('source_passages')],
                     'unsupplied_observation_ids': [o['id'] for o in items if aliases[o['id']] not in supplied],
                     'admitted_observation_ids': sorted(admitted_ids),
                     'missing_evidence_ids': [o['id'] for o in items if not o.get('source_passages')],
                     'admitted_passages': len(evidence),
                     'rejected_candidates': sum(c['status']=='rejected' for c in candidates),
                     'authority': 'Located/relevance candidates only. Support, partial support, contradiction and methodological correctness remain unresolved.'}


def final_context(user_text, joined_text, observations, limit):
    """Same final request assembly for production and read-only offline replay.

    Identity/originals remain first. The residual budget now reserves literal
    evidence before redundant summary prose, with no inference-setting change.
    """
    import observation_accounting as oa
    marker, ending = '\nFile summaries:\n"""\n', '\n"""'
    tail = marker + joined_text + ending
    if not user_text.endswith(tail):
        raise ValueError('Final synthesis summary boundary does not match assembled input.')
    fixed = user_text[:-len(tail)]
    _, required = oa.instruction(observations, 'final', 0)
    needed = required['required_original_chars']
    remaining = max(0, limit - len(fixed + marker + ending) - needed)
    reserve = min(6000, int(remaining * .8))
    summary_budget = max(0, remaining - reserve)
    truncated = len(joined_text) > summary_budget
    if truncated:
        fixed += ('\nApplication context limitation: summary prose is reduced to reserve original '
                  'observations and literal evidence; omissions do not establish manuscript absence.\n')
        remaining = max(0, limit - len(fixed + marker + ending) - needed)
        reserve = min(6000, int(remaining * .8))
        summary_budget = max(0, remaining - reserve)
        summary, _ = literal_excerpt(joined_text, '', summary_budget)
        summary = summary or ''
    else:
        summary = joined_text
    prefix = fixed + marker + summary + ending
    room = limit - len(prefix)
    block, transport = oa.instruction(observations, 'final', max(0, room) if room >= 2500 else 0)
    transport.update(evidence_reserved_chars=reserve, file_summaries_original_chars=len(joined_text),
                     file_summaries_supplied_chars=len(summary), file_summaries_truncated=truncated,
                     fixed_context_exceeded=room < 2500, final_prompt_budget_chars=limit,
                     final_prompt_chars=len(prefix+block), final_prompt_estimated_tokens=len(prefix+block)/3.2,
                     final_prompt_actual_tokens=None)
    if truncated:
        transport['warnings'].append('FILE_SUMMARIES_CONTEXT_CAPACITY_EXCEEDED')
        transport['context_materially_limited'] = True
    return prefix + block, transport


# Narrow negative witnesses, not a manuscript/method classifier. Matching one
# cannot establish support or semantic equivalence. Unknown wording stays open.
_ISSUE_WITNESSES = {
    'participant_ethics': r'ethical? (?:approval|declaration|statement)|human[- ]participants?|informed consent',
    'model_specification': r'(?:machine[- ]learning|ML/DL|neural network|algorithm|hyperparameter|model specification)',
    'intervention_specification': r'intervention|training (?:protocol|method)|dosage|regimen|treatment duration|protocol fidelity|experimental manipulation',
    'repeated_summary': r'(?:repeated|identical) (?:rounded )?(?:means?|summar|control|values?|cells?)',
    'allocation': r'allocat(?:ion|ed)|randomi[sz](?:ation|ed)|blinding|concealment|divided into',
    'numerical_reconstruction': r'(?:reconstruct|inflat|computational|calculat).*?(?:p[- ]?values?|t[- ]?test)|p[- ]?values?.*?(?:inflat|t[- ]?test)',
    'effect_uncertainty': r'effect[- ]sizes?|confidence intervals?|uncertainty intervals?',
    'test_choice': r'(?:ordinal|appropriat(?:e|eness)).*?(?:test|scale)|(?:which|what|unspecified|unnamed) statistical test',
    'change_comparison': r'within[- ]group|between[- ]group|paired (?:test|analysis)|repeated[- ]measures|pre[- ]to[- ]post',
}
# Deliberately enumerated incompatible consolidations only. Overlap/shared
# sections, tables or generic statistical vocabulary never supplies approval.
_DISTINCT_PAIRS = {
    frozenset(('participant_ethics','model_specification')),
    frozenset(('participant_ethics','numerical_reconstruction')),
    frozenset(('participant_ethics','change_comparison')),
    frozenset(('intervention_specification','repeated_summary')),
    frozenset(('intervention_specification','model_specification')),
    frozenset(('allocation','numerical_reconstruction')),
    frozenset(('allocation','change_comparison')),
    frozenset(('effect_uncertainty','numerical_reconstruction')),
    frozenset(('test_choice','change_comparison')),
}


def claim_signature(text):
    """Formatting identity only: numeric tokens/relations/wording stay intact."""
    text = unicodedata.normalize('NFKC', text).replace('\\"', '"').replace("\\'", "'")
    text = re.sub(r'\*\*(.*?)\*\*', r'\1', text, flags=re.S)
    text = text.replace('`', '')
    text = re.sub(r'^\s*[-*]\s+', '', text)
    text = re.sub(r'^(?:Strength|Concern|Check|Evidence)\s*:\s*', '', text, flags=re.I)
    return tuple(t.text for t in qm.tokens(text))


def semantic_compatibility(original, target):
    """Only content identity/preservation is positively established without inference.

    Independent evidence support, partial support, contradiction by manuscript
    evidence, and methodological validity are never inferred here.
    """
    a, b = claim_signature(original), claim_signature(target)
    result = {'state': 'unresolved', 'relationship': 'not_established',
              'reason': 'Semantic compatibility requires inference or human judgement.',
              'support_state': 'unresolved', 'methodological_assessment': 'not_assessed'}
    if a and a == b:
        result.update(state='content_preserved', relationship='duplicate', reason='Exact complete claim-token identity only.')
    elif a and any(b[i:i+len(a)] == a for i in range(max(0,len(b)-len(a)+1))):
        result.update(state='content_preserved', relationship='complementary_component', reason='Complete original claim tokens retained contiguously; added interpretation unassessed.')
    elif a and b and tuple(t for t in a if t != 'not') == tuple(t for t in b if t != 'not') and a.count('not') != b.count('not'):
        result.update(state='incompatible',relationship='contradictory',reason='Otherwise identical claims differ in explicit negation.')
    else:
        aa = {key for key, pattern in _ISSUE_WITNESSES.items() if re.search(pattern,original,re.I)}
        bb = {key for key, pattern in _ISSUE_WITNESSES.items() if re.search(pattern,target,re.I)}
        conflicts = sorted((x,y) for x in aa-bb for y in bb-aa if frozenset((x,y)) in _DISTINCT_PAIRS)
        if conflicts:
            result.update(state='incompatible',relationship='related_but_distinct',
                          reason='Distinct unresolved issue is absent from target; negative witnesses only: '+str(conflicts))
        elif aa & bb:
            result.update(relationship='related_not_duplicate',reason='Related language is insufficient to establish preserved substantive meaning.')
    return result


def target_identity(stage, label, text):
    """Versioned host identity, independent of quotation/Markdown typography."""
    signature = [stage, label, claim_signature(text)]
    return 'T2-' + hashlib.sha256(json.dumps(signature,ensure_ascii=False).encode()).hexdigest()[:24]


def verification_bindings(items, decisions):
    """Explicit lineage of the host's apply operation, not model text similarity.

    Source verifier retains all nonduplicate items in order. Only its already
    validated exact-content duplicate removals may redirect an identity.
    """
    counts, labels = {}, {}
    for item in items:
        d = decisions.get(item.label)
        if d is not None and d.outcome == 'merged_into':
            continue
        prefix = item.label[0]
        counts[prefix] = counts.get(prefix,0)+1
        labels[item.label] = prefix+str(counts[prefix])
    result = {}
    for item in items:
        d = decisions.get(item.label)
        destination = d.duplicate_of if d is not None and d.outcome == 'merged_into' else item.label
        identity = target_identity('final',item.label,item.text)
        result[identity] = {'source_target':item.label, 'target_id':identity,
                            'final_targets':[labels[destination]] if destination in labels else [],
                            'action':d.outcome if d is not None else 'unchanged',
                            'basis':'explicit host verification transformation; no fuzzy matching'}
    return result


def measure_prompt(transport, prompt, tokenizer):
    """Use a local tokenizer when present; never issue a tokenisation/model call."""
    if transport is None:
        return
    if transport.get('budget_mode') == 'tokens':
        return    # already measured by token_budget, with its method recorded
    import llm_backend
    if isinstance(tokenizer, llm_backend.GGUFTokenizer):
        # Its encode() is a length/4 size hint, not a tokenizer; never record it as actual.
        transport['final_prompt_actual_tokens'] = None
        return
    try:
        if isinstance(prompt,(list,tuple)):
            transport['final_prompt_actual_tokens'] = len(prompt)
        elif tokenizer is not None and callable(getattr(tokenizer,'encode',None)):
            transport['final_prompt_actual_tokens'] = len(tokenizer.encode(prompt))
    except Exception:
        transport['final_prompt_actual_tokens'] = None
