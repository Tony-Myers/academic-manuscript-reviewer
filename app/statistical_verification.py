"""Deterministic statistical verification, separate from AI observations/verdicts.

Check components accept explicit inputs and retain assumptions. Unsupported
procedures/representations are reported, never coerced to an available test.
"""
import hashlib
import json
import math
import re
from decimal import Decimal, InvalidOperation

from statistical_calculations import PROCEDURES, CalculationUnavailable
import statistical_claims as claims
import statistical_inputs as inputs

CLASSIFICATIONS = {
    'verified_numerical_inconsistency': 'Verified numerical inconsistency',
    'conditional_inconsistency': 'Conditional inconsistency',
    'suspicious_unverified_result': 'Suspicious, unverified result',
    'missing_information': 'Missing information',
    'consistent_under_stated_assumptions': 'Consistent under stated assumptions',
}


def _json_safe(value):
    if isinstance(value,float) and not math.isfinite(value):return repr(value)
    if isinstance(value,dict):return {k:_json_safe(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [_json_safe(v) for v in value]
    return value


def finding(check, provenance, classification, explanation, **fields):
    provenance=_json_safe(provenance);fields=_json_safe(fields)
    identity=json.dumps([1,check,provenance],sort_keys=True,ensure_ascii=False)
    return dict(id='STAT-'+hashlib.sha256(identity.encode()).hexdigest()[:16],
        check=check,classification=classification,label=CLASSIFICATIONS[classification],
        explanation=explanation,provenance=provenance,origin='deterministic statistical verification',
        methodological_validity='not independently established',**fields)


def evaluate_summary(summary, method='welch'):
    provenance=summary.get('provenance') or {}
    base={'original_inputs':summary,'reported_result':summary.get('reported_p'),
          'calculation':None,'assumptions':[],'limitations':[]}
    def unavailable(reason,status='missing_information'):
        return finding('summary_'+method,provenance,'missing_information',reason,status=status,**base)
    if not summary.get('identification_reliable'):
        return unavailable('Source values cannot be uniquely and reliably identified; no calculation attempted.', 'unreliable_inputs')
    if method not in PROCEDURES:
        return unavailable('Unsupported statistical procedure: '+str(method)+'. No substitute test applied.','unsupported_method')
    reported_method=summary.get('reported_method','unspecified')
    if reported_method not in ('unspecified','welch','student'):
        return unavailable('Reported procedure is unsupported for these summaries: '+reported_method+'.','unsupported_method')
    if summary.get('comparison') in ('paired','within_group','interaction','difference_in_differences','time_comparison_unspecified'):
        return unavailable('The independent-groups comparison is not established for dependent, change, interaction or time-labelled summaries; clarify the design and any required covariance/model information.','unsupported_comparison')
    if summary.get('spread_kind') not in ('sd','unspecified'):
        return unavailable('Dispersion is not identified as sample SD; SE or another spread is not substituted.','unsupported_dispersion')
    if summary.get('alternative','unspecified') not in ('unspecified','two-sided'):
        return unavailable('Only two-sided reconstruction is supported; the reported alternative is different.','unsupported_alternative')
    groups=summary.get('groups') or []
    if len(groups)!=2:return unavailable('Exactly two identified group summaries are required.')
    base['assumptions']=[
        {'assumption':'independent observations in two independent groups','established':summary.get('comparison')=='independent'},
        {'assumption':'reported spreads are corrected sample standard deviations','established':summary.get('spread_kind')=='sd'},
        {'assumption':'two-sided test of equal population means','established':summary.get('alternative')=='two-sided'},
        {'assumption':'t reference distribution is appropriate for the sampling/design','established':False},
        {'assumption':'reported p-value belongs to this exact row, contrast and procedure','established':False}]
    if method=='student':base['assumptions'].append({'assumption':'equal population variances','established':summary.get('equal_variances') is True})
    base['limitations']=['Summary-statistic reconstruction does not establish the original procedure, independence, distributional adequacy or correct comparison.',
        'Inputs are used as printed. Reported-p rounding is allowed; uncertainty due to rounded means/SDs is not fully bounded.',
        'Check the original PDF; extraction agreement is not independent authentication.']
    try:
        args=[groups[0][k] for k in ('mean','spread','n')]+[groups[1][k] for k in ('mean','spread','n')]
        calculation=PROCEDURES[method]['calculate'](*args)
    except CalculationUnavailable as exc:return unavailable(str(exc),'dependency_unavailable')
    except (ValueError,TypeError,KeyError,OverflowError,ZeroDivisionError) as exc:
        return unavailable('Insufficient/invalid numerical inputs: '+str(exc),'invalid_inputs')
    base['calculation']=calculation
    reported=summary.get('reported_p') or {}
    raw=reported.get('raw')
    if raw is None:return unavailable('No reported p-value was reliably identified; the conditional calculation cannot establish a discrepancy.')
    try:
        decimal=Decimal(str(raw));value=float(decimal)
        if not math.isfinite(value) or not 0<=value<=1:raise ValueError('p-value outside [0,1]')
        rounding=float(Decimal(5).scaleb(decimal.as_tuple().exponent-1))
    except (InvalidOperation,ValueError,TypeError,OverflowError):return unavailable('Reported p-value is invalid or ambiguous; no discrepancy verdict assigned.','invalid_reported_result')
    p=calculation['p_value'];op=reported.get('operator') or '='
    if value == 0 and decimal != 0:
        return unavailable('Reported result is below the supported floating-point comparison range.','unsupported_result_range')
    tolerance=max(rounding,8*math.ulp(value),8*math.ulp(p))
    if op=='=':agrees=abs(p-value)<=tolerance
    elif op=='<':agrees=p<value
    elif op=='≤':agrees=p<=value
    elif op=='>':agrees=p>value
    elif op=='≥':agrees=p>=value
    else:return unavailable('Unsupported reported-result operator.','unsupported_result')
    base['reported_p_rounding_tolerance']=tolerance
    label=PROCEDURES[method]['label']
    pdisplay=f"{p:.8g}" if p else 'below floating-point range (not an exact zero)'
    explanation=(f'Under an {label}, assuming independent groups, sample SDs and a two-sided comparison, '
        f'the reconstructed p-value is {pdisplay}; reported p {op} {raw}. ')
    explanation+=('These agree within the stated comparison tolerance; this does not validate the analysis.' if agrees else
        'This conditional discrepancy requires clarification of the statistical procedure and comparison; it does not establish that the published value is incorrect.')
    return finding('summary_'+method,provenance,
        'consistent_under_stated_assumptions' if agrees else 'conditional_inconsistency',explanation,
        status='calculated',**base)


def check_summaries(summaries,sources):
    return [evaluate_summary(s,method=s['reported_method'] if s['reported_method'] in PROCEDURES else 'welch') for s in summaries]


def check_repeats(summaries,sources):
    groups={}
    for summary in summaries:
        p=summary['provenance']
        for group in summary['groups']:
            signature=(p['source'],inputs.key(p['row']),inputs.key(group['label']),
                       Decimal(str(group['mean']).replace('−','-')),Decimal(str(group['spread']).replace('−','-')))
            groups.setdefault(signature,[]).append({'provenance':p,'group':group})
    result=[]
    for entries in groups.values():
        entries.sort(key=lambda e:(e['provenance']['source'],e['provenance']['page'],e['provenance']['table']))
        tables={(e['provenance']['page'],e['provenance']['table']) for e in entries}
        if len(tables)<2:continue
        provenance={'source':entries[0]['provenance']['source'],'occurrences':entries}
        result.append(finding('repeated_summary',provenance,'suspicious_unverified_result',
            'The same labelled row/group has identical reported rounded mean and spread across tables. '
            'Check the table contexts. This does not establish copying, unchanged individual measurements, fabrication or impossibility.'))
    return result


def check_claims(summaries,sources):
    groups={}
    for s in summaries:
        p=s['provenance'];groups.setdefault((p['source'],p['page'],p['table']),[]).append(s)
    for source,text in sources.items():
        for block in inputs.table_blocks(text):
            groups.setdefault((source,block['page'],block['table']),[])
    result=[]
    for (source,page,table),rows in groups.items():
        context=claims.threshold_context({source:sources[source]})
        for claim in claims.table_claims(sources[source],table):
            provenance={'source':source,'page':page,'table':table,'claim':claim,
                        'rows':[r['provenance'] for r in rows]}
            if claim['comparison_claim'] in ('within_group_change','interaction'):
                result.append(finding('comparison_scope',provenance,'missing_information',
                    'Two group summaries and a p-value column do not, on their own, establish within-group change or a group-by-time interaction. '
                    'The actual statistical comparison is unspecified here; no paired or interaction test is reconstructed.',
                    comparison_claim=claim['comparison_claim']))
            polarity=claim['significance']
            if polarity is None:continue
            if not rows or context['basis']=='ambiguous_declared_thresholds':
                result.append(finding('significance_language',provenance,'missing_information',
                    'Significance language was located, but complete numerical row binding or a unique declared decision rule is unavailable. No significance verdict is inferred.',
                    threshold_context=context))
                continue
            alpha=context['value']
            threshold_basis=context['basis']
            if alpha is None:
                alpha=context['conventional_comparator'] or 0.05
                threshold_basis='conventional_mentioned' if context['conventional_comparator'] else 'inferred_from_common_practice'
            states=[]
            for row in rows:
                p=row['reported_p'];op=p['operator'];value=p['raw']
                if value is None:continue
                value=float(value)
                if not 0<=value<=1:continue
                state=(value<alpha if op=='=' and value!=alpha else
                       True if op in ('<','≤') and value<alpha else
                       False if op in ('>','≥') and value>=alpha else None)
                if state is not None:states.append(state)
            if not states:continue
            agrees=all(s==polarity for s in states)
            classification='consistent_under_stated_assumptions' if agrees else 'missing_information'
            explanation=(f'For a comparator alpha of {alpha:g} ({threshold_basis}), the identified table p-values '
                + ('are compatible with' if agrees else 'do not all support')+' the adjacent significance language. '
                'The declared decision rule and identity of the claimed comparison must be checked. '
                'This does not establish equivalence, practical importance or validity of the analysis.')
            result.append(finding('significance_language',provenance,classification,explanation,
                threshold_context=context,threshold_used={'value':alpha,'basis':threshold_basis},
                reported_p_values=[r['reported_p'] for r in rows]))
    # Equivalence claims require their own design/test; non-significance alone is insufficient.
    for source,text in sources.items():
        for sentence in claims.sentences(text):
            positive=re.search(r'(?i)(?:were|are|was|is|show\w*|indicat\w*|demonstrat\w*|support\w*)\s+(?:(?:statistically|the)\s+)?(?:equivalen\w*|well[ -]balanced)',sentence)
            negated=re.search(r'(?i)(?:does? not|cannot|can not|not|never)\s+(?:establish|demonstrate|prove|imply|show|infer)|no evidence of equivalence',sentence)
            explicit_test=re.search(r'(?i)\bTOST\b|equivalence (?:test|margin)|two one[ -]sided',sentence)
            if positive and claims.NOT_SIG.search(sentence) and not negated and not explicit_test:
                result.append(finding('equivalence_inference',{'source':source,'statement':sentence},'missing_information',
                    'A non-significant comparison does not establish equivalence or successful balancing. Check for an appropriate equivalence design, margin and analysis.'))
    return result


def check_numeric_domains(summaries,sources):
    result=[]
    for s in summaries:
        values=[float(g['spread'].replace('−','-')) for g in s['groups']]
        raw=s['reported_p'].get('raw')
        invalid=min(values)<0 or raw is not None and not 0<=float(raw)<=1
        if invalid:
            # No extraction agreement is promoted to independent PDF checking.
            verified=s['provenance'].get('manually_verified') is True
            result.append(finding('numeric_domain',s['provenance'],
                'verified_numerical_inconsistency' if verified else 'suspicious_unverified_result',
                'An identified value is outside the domain of a sample SD or probability. '
                'This is a mathematical domain check; confirm the original value and column meaning against the PDF.',
                original_inputs=s))
    return result


def check_prose_significance(summaries,sources):
    result=[]
    pattern=re.compile(r'(?i)\bp\s*(?:-?value)?\s*(<=|>=|<|>|≤|≥|=)\s*('+inputs.NUMBER+r')')
    for source,text in sources.items():
        context=claims.threshold_context({source:text})
        for sentence in claims.sentences(text):
            if claims.PRACTICAL.search(sentence) and 'statistically' not in sentence.casefold():continue
            matches=list(pattern.finditer(sentence))
            if len(matches)!=1 or not claims.SIG.search(sentence) or claims.DECLARATION.search(sentence):continue
            if re.search(r'(?i)\bwhereas\b|\bwhile\b|\bbut\b|;',sentence):continue
            m=matches[0];value=float(m[2]);alpha=context['value']
            if not 0<=value<=1:continue
            polarity=not bool(claims.NOT_SIG.search(sentence))
            expected=None
            if alpha is not None:
                expected=(value<alpha if m[1]=='=' and value!=alpha else
                          True if m[1] in ('<','<=','≤') and value<alpha else
                          False if m[1] in ('>','>=','≥') and value>=alpha else None)
            agrees=expected is not None and expected==polarity
            start=text.find(sentence);page_matches=list(inputs.PAGE.finditer(text[:start]))
            page=int(page_matches[-1][1]) if page_matches else None
            result.append(finding('prose_significance',{'source':source,'page':page,'statement':sentence},
                'consistent_under_stated_assumptions' if agrees else 'missing_information',
                'A p-value and significance language occur in the same passage. Check that they concern the same outcome and comparison under the declared decision rule; co-occurrence alone does not establish that. '
                'Non-significance does not establish equivalence or practical importance.',
                reported_result={'raw':m[2],'operator':m[1]},threshold_context=context))
    return result


CHECKS=(check_summaries,check_repeats,check_claims,check_numeric_domains,check_prose_significance)


def verify_statistics(sources,numerical_records=(),model_items=(),manuscript_id=None):
    """No model calls, file writes, observation mutations or historical insertion."""
    summaries,issues=inputs.extract(sources,numerical_records,manuscript_id)
    findings=[]
    for check in CHECKS:findings.extend(check(summaries,sources))
    # Candidate overlap links do not certify a semantic merge or hide findings.
    for item in findings:
        p=item['provenance'];tables={str(p.get('table')).casefold()} if p.get('table') else {
            str(e['provenance']['table']).casefold() for e in p.get('occurrences',[])}
        labels={inputs.key(p['row'])} if p.get('row') else {
            inputs.key(e['provenance']['row']) for e in p.get('occurrences',[])}
        links=[]
        for model in model_items:
            body=getattr(model,'text','');model_tables={t.rstrip('.').casefold() for t in re.findall(r'(?i)\bTable\s+([A-Za-z0-9][\w.-]*)',body)}
            if not tables.intersection(model_tables):continue
            row_hit=any(label and ' '+label+' ' in ' '+inputs.key(body)+' ' for label in labels)
            topic_hit=(item['check']=='significance_language' and claims.SIG.search(body) or
                       item['check']=='comparison_scope' and re.search(r'(?i)within[ -]group|between[ -]group|interaction',body))
            if row_hit or topic_hit:links.append({'id':model.label,'basis':'possible topic/source overlap; semantic relationship not validated'})
        item['related_model_items']=links
    unique={f['id']:f for f in findings}
    return {'schema_version':1,'origin':'deterministic statistical verification',
        'supported_procedures':list(PROCEDURES),'findings':list(unique.values()),'extraction_issues':issues,
        'authority':'Calculations and pattern checks do not validate methodological interpretations. No AI observation or disposition is replaced.'}


def render(bundle):
    findings=bundle.get('findings',[]);issues=bundle.get('extraction_issues',[])
    if not findings and not issues:return ''
    lines=['\n\n# Deterministic statistical verification','',
        'Separate calculations and source-reading candidates; not model-generated criticisms or independent methodological validation.','']
    def clean(value):return str(value).replace('\n',' ').replace('\r',' ')
    for f in findings:
        p=f['provenance'];where='; '.join(clean(p.get(k)) for k in ('source','page','table','row') if p.get(k) is not None)
        links=', '.join(link['id'] for link in f.get('related_model_items',[]))
        lines.append('* '+f['id']+' — '+f['label']+' ('+where+'): '+clean(f['explanation'])+
                     (' Related model items: '+links+' (candidate links only).' if links else ''))
    if issues:lines+=['',f'Extraction/unsupported-layout issues: {len(issues)}. No missing or disputed numerical rows were reconstructed; inspect the statistical-verification JSON.']
    return '\n'.join(lines)+'\n'
