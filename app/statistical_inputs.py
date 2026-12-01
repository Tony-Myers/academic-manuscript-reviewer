"""Conservative, domain-independent two-group summary table adapter.

Only complete single-line mean ± spread rows with two explicit sample sizes
and page/table provenance are eligible. Wrapped or unsupported layouts are
reported, never reconstructed from Vision. Input text is never rewritten.
"""
import hashlib
import re
from decimal import Decimal

NUMBER = r'[+−-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+−-]?\d+)?'
PAGE = re.compile(r'\[Page\s+(\d+)\]')
TABLE = re.compile(r'(?mi)^\s*(?:#{1,6}\s*)?Table\s+([A-Za-z0-9][\w.-]*)[^\n]*')
GROUP = re.compile(r'([^|()\n]+?)\(\s*[Nn]\s*=\s*(\d+)\s*\)')
ROW = re.compile(r'^\s*(?P<row>.+?)\s*(?:\|\s*)?(?P<m1>'+NUMBER+r')\s*±\s*(?P<s1>'+NUMBER+
    r')\s*(?:\|\s*)?(?P<m2>'+NUMBER+r')\s*±\s*(?P<s2>'+NUMBER+
    r')\s*(?:\|\s*)?(?:(?P<op><=|>=|<|>|≤|≥|=)?\s*(?P<p>'+NUMBER+r'))?\s*\|?\s*$')


def key(text):
    return ' '.join(re.findall(r'\w+', text.casefold()))


def table_blocks(text):
    pages = list(PAGE.finditer(text or ''))
    spans = [(int(m[1]), text[m.end():pages[i+1].start() if i+1<len(pages) else len(text)])
             for i,m in enumerate(pages)] or [(None, text or '')]
    for page, body in spans:
        matches = list(TABLE.finditer(body))
        for i,m in enumerate(matches):
            yield {'page': page, 'table': m[1].rstrip('.'),
                   'text': body[m.start():matches[i+1].start() if i+1<len(matches) else len(body)]}


def rows(block):
    parsed = []
    for line in block.splitlines():
        m = ROW.fullmatch(line)
        if not m or not re.search(r'[^\W\d_]', m['row']):
            continue
        raw = m.groupdict()
        raw['row'] = raw['row'].strip(' |')
        raw['raw_row'] = line
        parsed.append(raw)
    return parsed


def numeric_signature(row):
    return [Decimal(row[k].replace('−','-')) if row[k] is not None else None
            for k in ('m1','s1','m2','s2','p')] + [row.get('op') or '=']


def extract(sources, numerical_records=(), manuscript_id=None):
    summaries, issues = [], []
    for source, text in (sources or {}).items():
        blocks = list(table_blocks(text))
        if not blocks:
            issues.append({'source': source, 'status': 'unsupported_table_layout',
                           'reason': 'No explicit page/table-delimited summary table identified.'})
        identities = [(b['page'],b['table']) for b in blocks]
        for block in blocks:
            page, table, body = block['page'], block['table'], block['text']
            context = {'source': source, 'page': page, 'table': table}
            parsed = rows(body)
            group_matches = list(GROUP.finditer(body))
            if page is None or identities.count((page,table)) != 1 or len(group_matches) != 2:
                issues.append(dict(context, status='missing_information',
                    reason='A unique table, physical page and exactly two explicit group sample sizes are required.'))
                continue
            if not re.search(r'(?i)\bp\s*[- ]?value\b', body):
                issues.append(dict(context, status='unsupported_table_layout', reason='Result column identity is not established.'))
                continue
            groups = [m[1].strip() for m in group_matches]
            sizes = [int(m[2]) for m in group_matches]
            earlier=re.compile(r'(?i)\b(?:before|baseline|pre(?:[ -](?:test|intervention|period))?)\b')
            later=re.compile(r'(?i)\b(?:after|follow[ -]?up|post(?:[ -](?:test|intervention|period))?)\b')
            time_columns=bool(earlier.search(groups[0]) and later.search(groups[1])
                              or later.search(groups[0]) and earlier.search(groups[1]))
            labels = [key(x['row']) for x in parsed]
            # A local caption/header may identify a test. Do not assign a test
            # mentioned elsewhere in the manuscript to this table automatically.
            header = body[:body.find(parsed[0]['raw_row'])] if parsed else body
            last_row_end=max((body.find(row['raw_row'])+len(row['raw_row']) for row in parsed),default=0)
            notes='\n'.join(line for line in body[last_row_end:].splitlines() if re.match(
                r'(?i)^\s*(?:[*†‡]\s*)?(?:notes?\b|values\b|data\b|all\s+(?:values|data|p)\b|SD\b|SE\b|SEM\b|p[- ]?values?\b)',line))
            definition_scope=header+'\n'+notes
            method = ('paired' if re.search(r'(?i)\bpaired\b', definition_scope) else
                      'mann_whitney' if re.search(r'(?i)mann[– -]whitney', definition_scope) else
                      'welch' if re.search(r'(?i)\bwelch', definition_scope) else
                      'student' if re.search(r'(?i)\bstudent', definition_scope) else
                      'unsupported' if re.search(r'(?i)\b(?:ANOVA|ANCOVA|wilcoxon|regression|mixed[ -]effects|permutation|bootstrap|kruskal|fisher|chi[ -]?square|bayes\w*)\b',definition_scope) else 'unspecified')
            spread = ('se' if re.search(r'(?i)standard errors?|\bSEM\b|mean\s*±\s*SE\b', definition_scope) else
                      'sd' if re.search(r'(?i)standard deviations?|\bSDs?\b',definition_scope) else 'unspecified')
            alternative = 'one-sided' if re.search(r'(?i)one[ -](?:sided|tailed)',definition_scope) else 'unspecified'
            eligible = 0
            for raw in parsed:
                if labels.count(key(raw['row'])) != 1:
                    issues.append(dict(context,row=raw['row'],status='ambiguous_row',reason='Repeated row label; no unique contrast binding.'));continue
                counterparts = [r for r in numerical_records or () if r.get('source') == source
                                and r.get('physical_page') == page and str(r.get('table')) == table]
                readings, conflicts = [], []
                for other in counterparts:
                    visual = [v for v in rows((other.get('vision') or {}).get('representation') or '')
                              if key(v['row']) == key(raw['row'])]
                    readings.append({'text':raw['raw_row'], 'vision':visual,
                                     'vision_origin':(other.get('vision') or {}).get('origin')})
                    if len(visual) != 1 or numeric_signature(raw) != numeric_signature(visual[0]):
                        conflicts.append('Vision reading absent, ambiguous or numerically different for this row.')
                if conflicts:
                    issues.append(dict(context,row=raw['row'],status='extraction_discrepancy',
                        representations=readings,reason=' '.join(conflicts)));continue
                provenance = dict(context,row=raw['row'],columns=groups,raw_row=raw['raw_row'],
                    source_text_sha256=hashlib.sha256(text.encode()).hexdigest(),manuscript_id=manuscript_id,raw_header=header,raw_notes=notes,
                    source_authentication='literal PDF-text row located; original PDF not independently checked',
                    extraction_status='bounded_complete_row',representations=readings)
                summaries.append({'groups':[{'label':groups[i], 'mean':raw['m'+str(i+1)],
                    'spread':raw['s'+str(i+1)],'n':sizes[i]} for i in range(2)],
                    'spread_kind':spread,'reported_method':method,'alternative':alternative,
                    'comparison':'paired' if method=='paired' else 'time_comparison_unspecified' if time_columns else 'unspecified',
                    'reported_p':{'raw':raw['p'],'operator':raw['op'] or '='},
                    'provenance':provenance,'identification_reliable':True})
                eligible += 1
            unparsed = [line for line in body.splitlines() if '±' in line and not ROW.fullmatch(line)]
            if unparsed or not parsed:
                issues.append(dict(context,status='unsupported_or_wrapped_rows',raw_lines=unparsed,
                    reason='Incomplete/wrapped numerical rows were not reconstructed; other complete rows may be eligible.'))
    return summaries, issues
