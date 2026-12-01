"""Bounded literal evidence selection; lexical matches never establish support.

No inference, configuration changes, statistical calculations or accounting
mutations. Retrieval limits bound work, not the completeness of the manuscript.
"""
import copy
import re
import math
from collections import Counter

_NEED = re.compile(r'\b(?:allocat|random|conceal|protocol|contrast|outcome|compar|threshold|significan|statistic|dependen|measur|missing|bias|confound|validat|replicat|reproduc|calibrat|estim|uncertain|interven|experiment|design)\w*',re.I)

_PROCEDURE = re.compile(r'\b(?:was|were)\s+(?:(?:not|randomly)\s+)?(?:conducted|performed|assigned|allocated|measured|recorded|prespecified|defined|set|used)\b',re.I)

_STOP = set('the and that this these those with from were have has was are for not reported report study manuscript table figure concern unclear should could would whether their which what how does used use information described provided results methods section data analysis evidence significant statistical'.split())

def terms(text):
    return {w.lower() for w in re.findall(r"[\w]+(?:[.-][\w]+)*", text or '')
            if len(w) > 2 and w.lower() not in _STOP}


def _prose_units(text):
    """Exact sentence/row spans. Do not split decimals, abbreviations or rows.

    Headings and short initials are carried with the following sentence, never
    offered alone. Semicolons and within-sentence qualifications stay intact.
    """
    spans = []
    start = 0
    for m in re.finditer(r'(?<=[.!?])\s+(?=[A-Z“"(]|\d+[.]\s*[A-Z])|\n\s*\n', text):
        end = m.start()
        candidate = text[start:end]
        # An atomic numerical row must not be split by a sentence detector.
        line_start = text.rfind('\n', start, end) + 1
        line_end = text.find('\n', end)
        if line_end < 0: line_end = len(text)
        if any(c in text[line_start:line_end] for c in ('|', '\t', '±')):
            continue
        if len(re.findall(r'\b[A-Za-z]{3,}\b', candidate)) < 4:
            continue
        if re.search(r'\d[.]\s*$',candidate) or not candidate.rstrip().endswith(('.', '!', '?')):
            continue
        spans.append((start, end)); start = m.end()
    if text[start:].rstrip().endswith(('.', '!', '?')): spans.append((start, len(text)))
    return [(a, b) for a, b in spans
            if len(re.findall(r'\b[A-Za-z]{3,}\b', text[a:b])) >= 4]


def units(text):
    # Keep numerical rows atomic, and keep their values even if they contain
    # fewer prose words than a sentence. No cell-wise clipping is allowed.
    result=[];start=0;offset=0
    for line in text.splitlines(keepends=True):
        if any(mark in line for mark in ('|', '\t')) or ('±' in line and not re.search(r'\b(?:was|were|is|are|showed|reported|reached|had)\b',line,re.I)):
            result.extend((start+a,start+b) for a,b in _prose_units(text[start:offset]))
            a=offset;b=offset+len(line.rstrip())
            if text[a:b].strip():result.append((a,b))
            start=offset+len(line)
        offset+=len(line)
    result.extend((start+a,start+b) for a,b in _prose_units(text[start:]))
    return result


def _context_windows(text, limit):
    """Complete literal units with the existing adjacent-qualification protection."""
    raw=units(text)
    qualified=[]
    qualifier=re.compile(r'^\s*(?:however|nevertheless|nonetheless|but|unless|except|in contrast|although)\b',re.I)
    for n,(a,b) in enumerate(raw):
        left=n;right=n
        if n and qualifier.search(text[a:b]):left=n-1
        while right+1<len(raw) and qualifier.search(text[raw[right+1][0]:raw[right+1][1]]):right+=1
        qualified.append((raw[left][0],raw[right][1]))
    return list(dict.fromkeys((a,b) for a,b in qualified if b-a <= limit))

def excerpts(text, questions, limit, max_excerpts=3):
    """Distinct bounded exact slices for different questions; no paraphrasing.

    Whole units only. A too-large qualified sentence is excluded rather than
    truncated. Overlap is a clause-location candidate, never authentication of
    a claim or an assessment of its methodological correctness.
    """
    available = _context_windows(text, limit)
    if not available: return []
    selected = []
    def score(question, ab):
        body=text[ab[0]:ab[1]];query=terms(question)
        quotes=re.findall(r'["“]([^"”]{8,})["”]',question)
        quoted=set().union(*(terms(q) for q in quotes)) if quotes else set()
        overlap=query & terms(body)
        normal=lambda value: re.sub(r'\s+',' ',value).casefold()
        exact=any(normal(q) in normal(body) for q in quotes)
        qualifying=bool(re.search(r'\b(?:only|unless|except|not|without|however)\b',body,re.I)) and len(overlap)>=2
        return (int(qualifying),int(exact),len(quoted & terms(body))/max(1,len(quoted)),
                len(overlap)/max(1,len(query)),len(overlap))
    for question in questions:
        ranked = sorted(available, key=lambda ab: (tuple(-v for v in score(question,ab)), ab[0]))
        if not ranked or not terms(question) & terms(text[ranked[0][0]:ranked[0][1]]): continue
        span = ranked[0]
        if span not in selected: selected.append(span)
    for span in available:
        body=text[span[0]:span[1]]
        if re.search(r'\b(?:only|unless|except|not|without|however)\b',body,re.I) and any(len(terms(q)&terms(body))>=2 for q in questions):
            if span not in selected:selected.append(span)
    # Most specific question/clause match first; different question clauses
    # remain available as separately receipted bounded excerpts.
    selected.sort(key=lambda ab: (tuple(-v for v in max(score(q,ab) for q in questions)),ab[0]))
    # Adjacent/overlapping question witnesses share one literal window when
    # it fits, saving repeated provenance without dropping any source bytes.
    merged=[]
    for a,b in sorted(selected):
        if merged and a>=merged[-1][1] and not text[merged[-1][1]:a].strip() and b-merged[-1][0]<=limit:
            merged[-1]=(merged[-1][0],max(merged[-1][1],b))
        elif merged and a<merged[-1][1] and max(b,merged[-1][1])-merged[-1][0]<=limit:
            merged[-1]=(merged[-1][0],max(merged[-1][1],b))
        else:merged.append((a,b))
    merged.sort(key=lambda ab: (tuple(-v for v in max(score(q,ab) for q in questions)),ab[0]))
    return merged[:max_excerpts]


def _low_value_fragment(text):
    """Detect principally locator material, never discard source context.

    A header embedded in substantive prose does not make the prose furniture.
    Numerical rows remain eligible; a bare caption needs its linked question.
    """
    prose = bool(re.search(r"\b(?:is|are|was|were|has|have|had|"
                           r"used|selected|divided|assigned|reported|measured|defined)\b|"
                           r"\b(?:can|may|should|must)\s+[a-z]{3,}\b", text, re.I))
    if prose:
        return False
    locator = bool(re.search(r"https?://|www\.|doi\.org|copyright|journal\s+home\s*pag\s*e|"
                             r"received\s+\d|accepted\s+\d", text, re.I))
    bibliography = bool(re.search(r"\b[A-Z]\.\s*(?:[A-Z]\.|[A-Z][a-z]+)", text)
                        and re.search(r"\b(?:19|20)\d{2}\b", text))
    numeric_row = any(mark in text for mark in ('±', '|', '\t')) and bool(re.search(r'\d', text))
    heading = not text.rstrip().endswith(('.', '!', '?')) and not numeric_row
    return (locator or bibliography or heading or len(terms(text)) < 3) and not numeric_row


def _location_tokens(text):
    # Keep numerical signs/operators and leading decimal points; ordinary
    # sentence-edge punctuation is not part of a source-location witness.
    return re.findall(r"[^\W_]+(?:[.-][^\W_]+)*|\.(?=\d)|[+−<>=±%\-]",text.casefold())


def _quoted_source_location(quote, text, body_tokens=None):
    # Punctuation at quotation edges varies in model observations. Match a
    # complete lexical token sequence, preserving negation, values/operators;
    # this locates a candidate, never authenticates the quotation.
    query=_location_tokens(quote)
    if not (len(terms(quote))>=2 or (len(query)>=3 and terms(quote))):
        return False
    body=body_tokens if body_tokens is not None else _location_tokens(text)
    return any(body[n:n+len(query)]==query for n in range(len(body)-len(query)+1))


def order_candidates(entries, supplied):
    """Evidence-aware ordering; a model binding never establishes support.

    Score once per candidate from its existing source/observation relationships.
    Literal source quotations and disputed-source context outrank generic
    procedure grammar. Use the strongest linked match, never raw link count.
    Source diversity breaks ties inside the same evidence class, not quotas.
    """
    frequencies = Counter(t for e in entries for t in terms(e['text']))
    weights = {t: 1 + math.log((len(entries)+1)/(n+1)) for t,n in frequencies.items()}
    for e in entries:
        body_terms = terms(e['text'])
        body_tokens = _location_tokens(e['text'])
        unit_signals=[(terms(e['text'][a:b]), bool(_PROCEDURE.search(e['text'][a:b]) and
                       re.search(r'\b(?:only|unless|except|not|without)\b',e['text'][a:b],re.I)))
                      for a,b in units(e['text'])]
        records = e.get('observation_records') or [
            {'alias': alias, 'text': q, 'file_decision': {}}
            for alias,q in zip(e['linked'],e['questions'])]
        matches=[]
        for record in records:
            question=record.get('text') or ''; query=terms(question); overlap=query & body_terms
            quotes=[quote for quote in re.findall(r'["“]([^"”]{8,})["”]',question)
                    if _quoted_source_location(quote,e['text'],body_tokens)]
            direct=bool(quotes) or len(overlap)>=2
            decision=record.get('file_decision') or {}
            bound=(decision.get('complete') is True and
                   bool(re.match(r'^C\d+$',str(decision.get('target') or ''))))
            contested=any('NUMERICAL' in str(flag) or 'RELATIONSHIP' in str(flag)
                          for flag in decision.get('problems') or [])
            # Method cues only supplement an independently located match.
            consequential=bound or contested or bool(_NEED.search(question))
            qualified_procedure=any(qualifying and len(query & words)>=2
                                    for words,qualifying in unit_signals)
            if quotes and (bound or contested):rank,basis=0,'source-anchored concern'
            elif direct and record.get('statistical_context'):rank,basis=1,'statistical source context'
            elif qualified_procedure:rank,basis=2,'qualified procedure context'
            elif quotes and consequential:rank,basis=2,'direct source quotation'
            elif quotes:rank,basis=3,'direct source quotation'
            elif direct and (bound or contested):rank,basis=2,'bound source context'
            elif direct:rank,basis=3,'linked source context'
            else:rank,basis=4,'associated fragment'
            score=math.fsum(weights[t] for t in sorted(overlap))/math.sqrt(max(1,len(query)))
            # Strongest source match, not the number of repeated associations.
            matches.append((rank,-score,record.get('alias') or '',basis,quotes,
                            str(decision.get('target') or ''),qualified_procedure))
        best=min(matches) if matches else (4,0,'','associated fragment',[],'',False)
        low=_low_value_fragment(e['text'])
        rank=5 if low else best[0]
        active=bool(set(e['linked']) & supplied)
        e['ranking']={'class':rank,'basis':'source-location context' if low else best[3],
                      'matched_observation':best[2], 'file_target':best[5],
                      'source_quotation_located':bool(best[4]),'lexical_relevance':-best[1],
                      'locator_material':low,'serves_supplied_observation':active,
                      'procedural_context':bool(best[0]<=3 and _PROCEDURE.search(e['text'])),
                      'qualified_procedure_context':best[6],
                      'authority':'selection aid only; quotation authentication, support and correctness unresolved'}
        e['priority_reason']=e['ranking']['basis']
    remaining=list(entries);ordered=[];sources=set()
    while remaining:
        def key(e):
            r=e['ranking']
            return (not r['serves_supplied_observation'],r['class'],not r['qualified_procedure_context'],e.get('source') in sources,
                    -r['lexical_relevance'],not r['procedural_context'],len(e['text']),e['first'],e['key'])
        e=min(remaining,key=key);remaining.remove(e);ordered.append(e);sources.add(e.get('source'))
    return ordered


def _question_anchor(text, questions):
    """Literal query anchors, not a judgement of numerical importance/support.

    Digits in a fragment (including citation years) alone do not justify
    preserving it whole. Ignore leading observation enumeration numbers.
    Matching quoted wording remains a source-location aid only.
    """
    numbers = lambda value: set(re.findall(r"(?<![\w.])[+−-]?\d+(?:\.\d+)?(?:[eE][+−-]?\d+)?(?![\w.])", value))
    normalize = lambda value: re.sub(r"\s+", " ", value).strip().casefold()
    source_numbers = numbers(text)
    for question in questions:
        question = re.sub(r"^\s*(?:[-*]\s+|\d+[.)]\s+)", "", question)
        if source_numbers & numbers(question):
            return True
        if any(normalize(quote) in normalize(text)
               for quote in re.findall(r'["“]([^"”]{8,})["”]', question)):
            return True
    return False


def pack_index(entries, budget, room, header, render):
    admitted = []; excluded = []; blocks = []; used = budget.count(header)
    pending = []
    for e in entries:
        e = dict(e, stable_id='X'+e['key'][:16])
        # Keep meaningful full fragments when affordable. First-pass selection
        # is query guided as soon as any excerpt is needed.
        cap = max(120, min(180, (room-used)//3))
        chars = max(180, int(len(e['text'])*cap/max(1,budget.count(e['text']))))
        numeric_rows=sum('±' in line or '|' in line or '\t' in line for line in e['text'].splitlines())
        qualified_numerical=bool(e.get('resolution_questions')) and bool(re.search(r'\d',e['text'])) and bool(re.search(r'\b(?:only|unless|except|not|without|however)\b',e['text'],re.I)) and _question_anchor(e['text'],e['resolution_questions'])
        # For a bound qualitative quotation, prefer its complete source clause
        # to unrelated surrounding prose. Numerical/statistical source context
        # keeps the established intact-fragment preference.
        focused = (e.get('ranking',{}).get('class') == 0 and
                   not e.get('statistical_context') and numeric_rows < 2)
        question_order = list(e.get('resolution_questions',[])+e['questions'])
        if focused:
            matched=e['ranking'].get('matched_observation')
            question_order = [q for alias,q in zip(e['linked'],e['questions']) if alias==matched] + question_order
            qualified_numerical = False
        intact = budget.count(e['text']) <= (max(cap,320) if numeric_rows>=2 or qualified_numerical else cap)
        spans = [(0,len(e['text']))] if intact and units(e['text']) else excerpts(e['text'],question_order,chars)
        if focused and not intact:
            primary_questions=[q for alias,q in zip(e['linked'],e['questions'])
                               if alias==e['ranking'].get('matched_observation')]
            quoted=[q for question in primary_questions
                    for q in re.findall(r'["“]([^"”]{8,})["”]',question)
                    if len(re.findall(r'\w+',q))>=3]
            located=[span for span in _context_windows(e['text'],chars)
                     if any(_quoted_source_location(q,e['text'][span[0]:span[1]]) for q in quoted)]
            # Prefer the actual quoted clause to a loosely overlapping sentence.
            # Windows remain literal and retain adjacent qualifications.
            primary=sorted(located,key=lambda span:(span[1]-span[0],span[0]))[:1]
            if not primary:
                primary=excerpts(e['text'],primary_questions,chars,max_excerpts=1)
            if primary:
                first=primary[0]
                spans=(primary+[span for span in spans
                                if span[1]<=first[0] or span[0]>=first[1]])[:3]
        if not spans:
            reason=('complete_unit_capacity' if units(e['text']) and all(b-a>chars for a,b in units(e['text'])) else 'no_relevant_complete_excerpt')
            excluded.append({'key':e['key'],'linked':e['linked'],'reason':reason});continue
        pending.extend((e,a,b,len(spans)) for a,b in spans[1:])
        for a,b in spans[:1]:
            body=e['text'][a:b]; span=None if (a,b)==(0,len(e['text'])) else [a,b,len(e['text'])]
            identifier=e['stable_id']+f'-{a}-{b}'
            view=dict(e,stable_id=identifier)
            # This is a conservative lexical clause-location proxy, not a
            # semantic-support claim. Retain all fragment associations too.
            clause=[i for i,q in zip(e['linked'],e['questions']) if len(terms(q)&terms(body))>=2]
            block=render(0,view,body,span); cost=budget.count(block)
            if used+cost>room and span is None:
                # Whole-fragment preference must not waste a remaining slot.
                # Choose a complete query-guided unit now, before admission;
                # no already admitted passage is rebuilt or shortened.
                metadata=budget.count(render(0,view,'',[0,len(e['text']),len(e['text'])]))
                allowance=max(0,room-used-metadata)
                limit=int(len(e['text'])*allowance/max(1,budget.count(e['text'])))
                for left,right in excerpts(e['text'],e.get('resolution_questions',[])+e['questions'],limit):
                    if left==0 and right==len(e['text']):continue
                    candidate=e['text'][left:right];candidate_span=[left,right,len(e['text'])]
                    candidate_id=e['stable_id']+f'-{left}-{right}'
                    candidate_block=render(0,dict(e,stable_id=candidate_id),candidate,candidate_span)
                    if used+budget.count(candidate_block)<=room:
                        body,span,identifier,block=candidate,candidate_span,candidate_id,candidate_block
                        cost=budget.count(block)
                        clause=[i for i,q in zip(e['linked'],e['questions']) if len(terms(q)&terms(body))>=2]
                        break
            if used+cost>room:
                excluded.append({'id':identifier,'key':e['key'],'linked':e['linked'],'reason':'capacity','tokens':cost,'excerpt':span});continue
            row={'id':identifier,'key':e['key'],'source':e['source'],'manuscript_id':e.get('manuscript_id'),
                 'page':e.get('page'),'linked':list(e['linked']),'fragment_associations':list(e['linked']),
                 'clause_candidate_links':clause,'fragment_only_links':[i for i in e['linked'] if i not in clause],
                 'link_authority':'lexical clause-location candidate only; relevance and support unresolved',
                 'observation_origins':e.get('observation_origins',{}),'tokens':cost,'truncated':bool(span),
                 'excerpt':span,'text':body,'block':block,'priority_reason':e['priority_reason'],'method':e['method'],'ranking':e.get('ranking',{})}
            admitted.append(row);blocks.append(block);used+=cost
        # No rescue repacking: admissions are fixed literal slices, individually receipted.
    for e,a,b,_ in pending:
        # Reuse the same formatter/receipt construction without recursively
        # selecting clauses. Each distinct span receives its own stable ID.
        body=e['text'][a:b];span=[a,b,len(e['text'])]
        view=dict(e,stable_id=e['stable_id']+f'-{a}-{b}')
        block=render(0,view,body,span);cost=budget.count(block)
        if used+cost>room:
            excluded.append({'id':view['stable_id'],'key':e['key'],'linked':e['linked'],'reason':'capacity','tokens':cost,'excerpt':span});continue
        clause=[i for i,q in zip(e['linked'],e['questions']) if len(terms(q)&terms(body))>=2]
        admitted.append({'id':view['stable_id'],'key':e['key'],'source':e['source'],'manuscript_id':e.get('manuscript_id'),
                         'page':e.get('page'),'linked':list(e['linked']),'fragment_associations':list(e['linked']),
                         'clause_candidate_links':clause,'fragment_only_links':[i for i in e['linked'] if i not in clause],
                         'link_authority':'lexical clause-location candidate only; relevance and support unresolved',
                         'observation_origins':e.get('observation_origins',{}),'tokens':cost,'truncated':True,
                         'excerpt':span,'text':body,'block':block,'priority_reason':e['priority_reason'],'method':e['method'],'ranking':e.get('ranking',{})})
        blocks.append(block);used+=cost
    text=header+''.join(blocks) if blocks else ''
    return text,{'admitted':admitted,'excluded':excluded,'tokens':budget.count(text) if text else 0}


def retrieve_candidates(observations, manuscripts, *, max_queries=16, max_searches=36, max_candidates=24):
    """Existing BM25 retrieval, bounded unresolved evidence needs across sources.

    Search the origin too when its saved chunk did not locate a useful clause.
    Identical questions share a search. No-match means not located, never absent.
    Original records and their accounting identities are never changed.
    """
    import review_pipeline as rp
    result=copy.deepcopy(observations);seen={}; searches=[];added=0; block_cache={}
    eligible=[]
    for o in result:
        q=o.get('original','');fd=o.get('file_decision') or {}
        unresolved = (fd.get('disposition') in (None,'Unresolved','VerificationQuestion','Merged','SupportingEvidence','Excluded')
                      or not fd.get('complete',True))
        material=bool(re.search(r'\?|\b(?:unclear|missing|not reported|not specified|allocation|random|protocol|contrast|outcome|measurement|procedure|conceal|independent|dependen|method)\w*\b',q,re.I))
        if unresolved and material: eligible.append(o)
    eligible.sort(key=lambda o: (not bool(_NEED.search(o.get('original',''))), '?' not in o.get('original',''), (o.get('file_decision') or {}).get('disposition') not in ('Unresolved','VerificationQuestion'),len(o.get('original',''))))
    for o in eligible:
        q=o['original'];signature=tuple(sorted(terms(q)))
        if signature not in seen and len(seen)>=max_queries:continue
        if signature not in seen:
            found=[]
            for source,text in manuscripts.items():
                if len(searches)>=max_searches or added>=max_candidates:break
                diag={}
                quotes=re.findall(r'["“]([^"”]{8,})["”]',q)
                focus=' '.join(quotes) if quotes else q
                passages=rp.select_passages(focus,text,1200,diagnostics=diag,require_relevance=True)
                # Exact quoted source wording is a location witness, not a
                # support judgement. Search the same bounded source blocks;
                # preserve their original bytes/page and the global limits.
                if quotes:
                    from passage_retrieval import bounded_blocks
                    if source not in block_cache:
                        block_cache[source]=bounded_blocks(rp._qa_blocks(text),1200)[0]
                    norm=lambda x: re.sub(r'\s+',' ',x).strip().casefold()
                    anchors=[(page,body) for page,body in block_cache[source]
                             if any(norm(quote) in norm(body) for quote in quotes)]
                    passages=list(dict.fromkeys(anchors+passages))[:2]
                    diag['quoted_phrase_candidates']=len(anchors)
                searches.append({'observation_id':o['id'],'observation_source':o.get('source'),'evidence_source':source,**diag})
                for page,body in passages[:2]:
                    if added>=max_candidates:break
                    # No automatic conclusion from overlap. Original source text only.
                    if len(terms(q)&terms(body))<2:continue
                    found.append({'source':source,'page':page,'text':body,'selection_role':'relevance_candidate',
                                  'extraction_method':'supplied extracted text; bounded cross-document BM25 retrieval'})
                    added+=1
            seen[signature]=found
        existing={(p.get('source') or o.get('source'),p.get('page'),p.get('text')) for p in o.get('source_passages',[])}
        for p in seen[signature]:
            if (p['source'],p['page'],p['text']) not in existing:o.setdefault('source_passages',[]).append(copy.deepcopy(p))
    return result,{'max_queries':max_queries,'max_searches':max_searches,'max_candidates':max_candidates,
                   'queries':len(seen),'searches':searches,'candidates_retrieved':added,
                   'authority':'not located is not absent; extraction may be incomplete; support unresolved'}


def remove_last(text,receipt,budget):
    """One explicit removal; all remaining bytes/IDs/links remain unchanged."""
    receipt=copy.deepcopy(receipt); dropped=receipt['admitted'].pop(); block=dropped['block']
    if text.count(block)!=1:raise ValueError('Evidence receipt does not identify exactly one prompt block')
    text=text.replace(block,'',1)
    receipt['excluded'].append({'id':dropped['id'],'key':dropped['key'],'linked':dropped['linked'],
                               'reason':'final_validation_capacity','excerpt':dropped['excerpt']})
    receipt['passages_admitted']=len(receipt['admitted']);receipt['passages_excluded']=len(receipt['excluded'])
    from final_evidence import coverage_statement
    whole=receipt.get('sources_complete',[])
    represented={a['source'] for a in receipt['admitted']}
    indexed=[n for n in receipt['roles'] if n in represented and n not in whole]
    old=coverage_statement(receipt['roles'],receipt['source_refs'],whole,receipt['sources_passages_only'],receipt.get('extraction_notes'))
    new=coverage_statement(receipt['roles'],receipt['source_refs'],whole,indexed,receipt.get('extraction_notes'))
    if text.count(old)!=1:raise ValueError('Source-coverage receipt does not match prompt')
    text=text.replace(old,new,1)
    receipt['sources_passages_only']=indexed
    receipt['sources_not_represented']=[n for n in receipt['roles'] if n not in whole and n not in indexed]
    receipt['tokens']=budget.count(text)
    receipt['observations_linked_to_admitted_passages']=sorted({i for a in receipt['admitted'] for i in a['linked']} | set(receipt.get('observations_linked_to_complete_sources',[])))
    receipt['source_coverage_pages']=sorted({(a['manuscript_id'],a['page']) for a in receipt['admitted'] if a['page'] is not None},key=str)
    receipt['unresolved_provenance']=[a['id'] for a in receipt['admitted'] if a['page'] is None or not a['manuscript_id']]
    return text,receipt,{'action':'removed','id':dropped['id'],'key':dropped['key'],
                         'fragment_associations_removed':dropped['linked'],
                         'clause_candidate_links_removed':dropped['clause_candidate_links'],
                         'reason':'final_validation_capacity'}
