"""Generic claim/threshold candidates, never methodological proof from keywords."""
import re

NUM = r'(?:0?\.\d+|1(?:\.0+)?)'
DECLARATION = re.compile(r'(?:α|alpha|significance\s+(?:level|threshold)|level\s+of\s+significance)'
    r'\s*(?:was|is|of|=|:)?\s*(?:set\s+(?:at|to)\s*)?(?:[pPα]\s*[<≤=]\s*)?('+NUM+r')'
    r'|[pP]\s*(?:<=|≤|<)\s*('+NUM+r')\s*(?:was|were|is)\s*(?:considered|regarded|accepted|deemed)'
    r'\s*(?:to\s+be\s+)?(?:statistically\s+)?significan'
    r'|significance\s+was\s+(?:set|accepted|defined)\s+(?:at|as)\s*[pP]?\s*(?:<=|≤|<|=)?\s*('+NUM+r')',re.I)
CONVENTIONAL = re.compile(r'(?i)\b(?:conventional|conventionally|commonly|usual|typically|traditional)\b')
PRACTICAL = re.compile(r'(?i)\b(?:practically|clinically|substantively|economically)\s+significant|\bpractical\s+significance')
SIG = re.compile(r'(?i)\b(?:statistically\s+)?significan(?:t|tly|ce)\b')
NOT_SIG = re.compile(r'(?i)\b(?:no|not|non|without)[ -]+(?:statistically\s+)?significan|\bnon-?significan|\binsignifican')
BEFORE = re.compile(r'(?i)\b(?:baseline|pre[ -]?(?:test|intervention)|before)\b')
WITHIN = re.compile(r'(?i)within[ -]group|pre[– -]post|compared\s+to\s+before|relative\s+to\s+before|change\s+from\s+baseline')
INTERACTION = re.compile(r'(?i)interaction|difference[ -]in[ -]differences|group\s*[×x*]\s*time')


def sentences(text):
    return [s.strip() for s in re.split(r'(?<=[.!?])\s+(?=[A-Z“])|\n\s*\n',text) if s.strip()]


def thresholds(sources):
    records=[]
    for source,text in (sources or {}).items():
        for sentence in sentences(text):
            if re.search(r'(?i)prior|dirichlet|cronbach|reliability coefficient|shape parameter',sentence) and not re.search(r'(?i)significance|decision rule',sentence):continue
            for match in DECLARATION.finditer(sentence):
                value=float(next(x for x in match.groups() if x is not None))
                if not 0<value<1:continue
                records.append({'source':source,'value':value,'text':sentence,
                    'basis':'conventional_mentioned' if CONVENTIONAL.search(sentence) else 'explicitly_declared',
                    'prespecification':'explicitly_reported' if re.search(r'(?i)pre[ -]?specif|a priori',sentence) else 'not_established'})
            if CONVENTIONAL.search(sentence) and not DECLARATION.search(sentence):
                for match in re.finditer(r'(?i)\bp\s*(?:<|≤)\s*('+NUM+r')',sentence):
                    records.append({'source':source,'value':float(match[1]),'text':sentence,
                        'basis':'conventional_mentioned','prespecification':'not_established'})
    return records


def threshold_context(sources):
    records=thresholds(sources)
    declared={r['value'] for r in records if r['basis']=='explicitly_declared'}
    conventional={r['value'] for r in records if r['basis']=='conventional_mentioned'}
    return {'records':records,'basis':'explicitly_declared' if len(declared)==1 else
            'ambiguous_declared_thresholds' if declared else 'conventional_mentioned' if conventional else 'no_threshold_identified',
            'value':next(iter(declared)) if len(declared)==1 else None,
            'conventional_comparator':next(iter(conventional)) if len(conventional)==1 else None,
            'prespecification':'not_established' if not records else
            ('explicitly_reported' if any(r['prespecification']=='explicitly_reported' for r in records) else 'not_established')}


def table_claims(source_text, table):
    # Remove table bodies so a header or quoted number cannot become a claim.
    from statistical_inputs import table_blocks
    prose=source_text
    for block in table_blocks(source_text):prose=prose.replace(block['text'],'')
    chunks=sentences(prose);result=[]
    for i,sentence in enumerate(chunks):
        if not re.search(r'(?i)\bTable\s+'+re.escape(str(table))+r'\b',sentence):continue
        if sentence not in source_text:continue
        window=[sentence]
        used=len(sentence)
        for following in chunks[i+1:]:
            if used+len(following)>6000 or re.search(r'\[Page\s+\d+\]',following):break
            used+=len(following)
            references=re.findall(r'(?i)\bTable\s+([A-Za-z0-9][\w.-]*)',following)
            if any(r.rstrip('.')!=str(table) for r in references):break
            window.append(following)
        # Exact substrings remain separate; no reconstructed source quotation.
        for statement in window:
            if statement not in source_text:continue
            normalized=re.sub(r'\s+',' ',statement)
            statistical_sig=bool(SIG.search(normalized)) and not (PRACTICAL.search(normalized) and 'statistically' not in normalized.casefold())
            if statistical_sig or WITHIN.search(normalized) or INTERACTION.search(normalized):
                result.append({'reference_passage':sentence,'statement':statement,
                    'significance':False if statistical_sig and NOT_SIG.search(normalized) else True if statistical_sig else None,
                    'comparison_claim':'interaction' if INTERACTION.search(normalized) else
                        'within_group_change' if WITHIN.search(normalized) else 'unspecified',
                    'association':'adjacent table-reference candidate; same statistical comparison not established'})
    unique={}
    for claim in result:
        identity=(claim['significance'],claim['comparison_claim'])
        if identity in unique:
            unique[identity].setdefault('additional_statements',[]).append(claim['statement'])
        else:unique[identity]=claim
    return list(unique.values())
