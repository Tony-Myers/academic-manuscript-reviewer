"""Optional single-call reviewer assistance; existing card/store contracts only."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import re
import time
import evidence_availability as ea
import llm_backend as lb
import review_pipeline as rp
import source_verification as sv
import token_budget as tb
import quote_match as qm
import language_style as ls

VERSION = 'integrated-reviewer-assistance-v3-dev'
ANSWER_TOKENS = 6000
# Harmonised with the established synthesis rule ("Major strengths: maximum 5").
MAX_STRENGTHS = 5
PROMPT = '''You assist a human manuscript reviewer, not write a peer-review report.
Read the entire supplied primary manuscript and supplements together. Return JSON
with a concise methodological overview and a prioritised set of considerations.
Identify the actual design, questions, analyses, outcomes and what the study can
establish. Attribute statistics to their exact outcome, group, time and analysis;
distinguish background/cited studies from this study. Do not invent facts.
For each consideration state: question, what the manuscript reports, why it
matters, uncertainty and what the reviewer should check. Include consequential
issues even if they are harder to verify than minor arithmetic discrepancies.
Classify as established_problem only for a demonstrated inconsistency/defect;
potential_concern for a defensible but unsettled concern; missing_information for
necessary detail not established from all supplied material. Methodological
alternatives are not established deficiencies. Acknowledgement or sensitivity
analysis matters: describe what the authors addressed and what remains unresolved.
No generic checklist, generic praise or recommendation to editors.
Separately list genuine strengths and defensible methodological decisions, but
only where the manuscript supports them. A defensible decision is a choice a
competent reviewer might question but which the design, data or stated
rationale justifies; say why it is defensible and what, if anything, limits it.
There is no required number: an empty strengths list is acceptable; list at
most five.
Consolidate overlapping observations into one consideration with all distinct
subquestions, qualifications and consequences retained. Do not repeat the same
issue as both a concern and a separate check. Different outcomes, comparisons or
assumptions remain distinct when they require different decisions. Aim for 4-8
considerations where warranted, at most 12; do not fill a quota.
For evidence give source names exactly as supplied and short, contiguous verbatim
passages with enough surrounding words to identify the analysis (at least six
words). Copy signs, numbers and punctuation accurately. Do not quote your own
interpretation as manuscript text. Include contrary/qualifying evidence. Never
infer absence from a passage alone. Missing information requires considering the
whole source, including Methods and supplements. Figures not accessible in text
and damaged tables are extraction limits, not proven manuscript deficiencies.
Visual transcriptions, when supplied, are model-generated readings of page
images of tables whose text layer looked damaged. They are not manuscript text:
use them to understand table content, say when a value comes from a visual
transcription, never quote them as evidence, and treat any disagreement with
the text layer as unresolved. The PDF remains authoritative.
Do not reconstruct p-values from summary statistics: record what would need to
be known before calculation. Non-significance does not establish equivalence,
balance, no confounding, or justify pooling. Adjusted p-values are compared with
alpha, not adjusted again. A test's name alone does not establish appropriateness.
The overview should explain the research question, design and analytical logic,
then delimit the conclusions supported. Do not turn it into a list of findings.
Keep the overview to about 160 words and each consideration field to one or two
short sentences. Do not invent power calculations, required sample sizes, effect
sizes or decision thresholds. Do not treat proxy outcomes as demonstrated
clinical or preventive endpoints. An apparent ethics inconsistency does not
establish missing approval or misconduct; ask what reconciles the statements.
Epistemic safeguards (apply equally in the overview and all consideration fields):
- Separate the manuscript's reported observations from your interpretation. Call
  an inconsistency established only after identifying incompatible statements
  about the same outcome, population, comparison and time point and considering
  reporting, extraction and definition differences. Otherwise preserve a question.
- Incomplete or inconsistent ethics reporting does not establish an ethical breach,
  absent approval, fabricated data or misconduct. Seek the study/data provenance,
  approval or exemption and reconciliation before drawing such conclusions.
- A non-significant result does not establish inadequate statistical power. Do not
  infer power from an observed p-value, or supply a required sample size without
  an established target effect, design, variance, alpha and desired power. Discuss
  uncertainty/precision and missing planning assumptions instead.
- Establish what a percentage's denominator represents: the entire sample, a
  subgroup, a time point or an analysis-specific population. Do not infer a
  denominator or reconstruct a percentage from nearby numbers or column headings
  alone. If the population and calculation are not established, ask for clarification
  and do not assert a discrepancy. Do not mix recruitment, demographic and analytic N.
- Non-randomisation limits causal identification; it is not alone proof of an
  inconsistent design or absence of a causal effect. Assess the actual identifying
  assumptions, temporal structure, confounding controls and sensitivity analyses.
  Distinguish unsupported causal wording from evidence that an effect is absent.
All interpretations remain AI proposals for the human reviewer to appraise.
'''
PROMPT += ls.BRITISH_ENGLISH_RULE + '\n'


def schema(sources=None):
    evidence = {'type': 'object', 'properties': {
        'source': ({'type': 'string', 'enum': list(sources)} if sources else {'type': 'string'}), 'quote': {'type': 'string'}},
        'required': ['source', 'quote'], 'additionalProperties': False}
    fields = {k: {'type': 'string'} for k in
              ('question', 'manuscript_reports', 'why_it_matters', 'uncertainty', 'reviewer_check')}
    fields['status'] = {'type': 'string', 'enum': ['established_problem', 'potential_concern', 'missing_information']}
    fields['evidence'] = {'type': 'array', 'items': evidence, 'maxItems': 3}
    strength_fields = {k: {'type': 'string'} for k in ('statement', 'manuscript_reports', 'why_defensible')}
    strength_fields['kind'] = {'type': 'string', 'enum': ['strength', 'defensible_decision']}
    strength_fields['evidence'] = {'type': 'array', 'items': evidence, 'maxItems': 3}
    return {'type': 'object', 'properties': {
        'overview': {'type': 'string'},
        'extraction_limits': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 4},
        'strengths': {'type': 'array', 'maxItems': MAX_STRENGTHS, 'items': {
            'type': 'object', 'properties': strength_fields, 'required': list(strength_fields), 'additionalProperties': False}},
        'considerations': {'type': 'array', 'maxItems': 12, 'items': {
            'type': 'object', 'properties': fields, 'required': list(fields), 'additionalProperties': False}}},
        'required': ['overview', 'extraction_limits', 'strengths', 'considerations'], 'additionalProperties': False}


def _evidence_checks(evidence, sources):
    """Mechanical location of proposed quotations; never repairs or infers a source."""
    if not isinstance(evidence, list) or len(evidence) > 3:
        raise ValueError('Invalid evidence list')
    checks = []
    for e in evidence:
        if not isinstance(e, dict) or not all(isinstance(e.get(k), str) for k in ('source', 'quote')):
            raise ValueError('Invalid evidence entry')
        # Compatibility for an explicit filename followed by a location.
        # Never infer a source from a basename, quote match or primary role.
        declared = e['source']
        matches = [name for name in sources if declared.startswith(name + ' ') and
                   re.match(r'(?i)(?:§|table\b|figure\b|abstract\b|ethical approval\b|conclusion\b|p(?:age)?\.?\s*\d)', declared[len(name)+1:])]
        bound = declared if declared in sources else (matches[0] if len(matches) == 1 else None)
        named = {bound: sources[bound]} if bound else {}
        check = qm.classify(e['quote'], qm.Manuscript(named))
        # Cards authenticate against all sources; require both scopes to agree.
        global_check = qm.classify(e['quote'], qm.Manuscript(sources))
        located = check.state == qm.EXACT and global_check.state == qm.EXACT
        checks.append(dict(e, bound_source=bound, located=located, reason=check.reason,
            source_binding='exact supplied name' if declared == bound else 'explicit supplied name plus location' if bound else 'unresolved',
            source_sha256=hashlib.sha256(named[bound].encode()).hexdigest() if named else None))
    return checks


def validate(data, sources):
    """Validate shape locally too; keep evidence failures rather than invent repairs."""
    if not isinstance(data, dict) or not isinstance(data.get('overview'), str) or not data['overview'].strip():
        raise ValueError('Integrated appraisal has no methodological overview')
    rows = data.get('considerations')
    if not isinstance(rows, list) or len(rows) > 12:
        raise ValueError('Invalid consideration register')
    limits = data.get('extraction_limits')
    if not isinstance(limits, list) or not all(isinstance(x, str) for x in limits):
        raise ValueError('Invalid extraction limits')
    # Strengths are optional in number (an empty list is valid). Records made
    # before strengths were requested have no field and are read as none.
    strengths_in = data.get('strengths', [])
    if not isinstance(strengths_in, list) or len(strengths_in) > MAX_STRENGTHS:
        raise ValueError('Invalid strengths list')
    strengths = []
    for index, row in enumerate(strengths_in, 1):
        if not isinstance(row, dict) or row.get('kind') not in ('strength', 'defensible_decision'):
            raise ValueError('Invalid strength kind')
        for key in ('statement', 'manuscript_reports', 'why_defensible'):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ValueError('Incomplete strength: ' + key)
        strengths.append(dict(row, id=f'IS{index}', evidence_checks=_evidence_checks(row.get('evidence'), sources)))
    kept, duplicates, seen = [], [], {}
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or row.get('status') not in schema()['properties']['considerations']['items']['properties']['status']['enum']:
            raise ValueError('Invalid consideration status')
        for key in ('question', 'manuscript_reports', 'why_it_matters', 'uncertainty', 'reviewer_check'):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ValueError('Incomplete consideration: ' + key)
        row = dict(row, id=f'I{index}', evidence_checks=_evidence_checks(row.get('evidence'), sources))
        # Only exact whole-record duplicates are mechanically collapsed. Semantic
        # consolidation belongs to the single integrated call, never lexical loss.
        key = json.dumps({k: row[k] for k in ('question', 'manuscript_reports', 'why_it_matters', 'uncertainty', 'reviewer_check', 'status', 'evidence')}, sort_keys=True)
        if key in seen:
            duplicates.append({'member': row['id'], 'retained': seen[key], 'basis': 'identical complete consideration'})
        else:
            seen[key] = row['id']; kept.append(row)
    return dict(data, strengths=strengths, considerations=kept, exact_duplicates=duplicates)


def _plain(value):
    # Keep model text within its field, never let it create report item markers.
    return re.sub(r'\s+', ' ', value).strip().replace('"', '’').replace('“', '’').replace('”', '’')


def _evidence_lines(row):
    text = ''
    for e in row['evidence_checks']:
        if e['located']:
            text += f'  Evidence ({_plain(e["source"])}): "{e["quote"]}"\n'
        else:
            text += f'  Evidence warning ({_plain(e["source"])}): proposed quotation could not be uniquely authenticated; inspect the source.\n'
    return text


def present(data, sources):
    report = '# Overall synopsis\n\n' + _plain(data['overview']) + '\n\n'
    report += 'AI methodological appraisal; passage location is checked mechanically. Interpretations and classifications require human judgement.\n\n'
    sections = {'strength': [], 'concern': [], 'prompt': []}
    for row in data.get('strengths', []):
        label = 'Defensible methodological decision' if row['kind'] == 'defensible_decision' else 'Strength'
        text = f"- Strength: {_plain(row['statement'])}\n"
        text += f"  **Type:** {label} (AI proposal; not independently established).\n"
        text += f"  **Manuscript reports:** {_plain(row['manuscript_reports'])}\n"
        text += f"  **Why it is defensible:** {_plain(row['why_defensible'])}\n"
        text += _evidence_lines(row)
        sections['strength'].append((row, text))
    for row in data['considerations']:
        kind = 'concern' if row['status'] == 'established_problem' else 'prompt'
        marker = 'Concern' if kind == 'concern' else 'Check'
        text = f"- {marker}: {_plain(row['question'])}\n"
        text += f"  **AI classification:** {row['status'].replace('_', ' ')} (not independently established).\n"
        for label, key in [('Manuscript reports', 'manuscript_reports'), ('Why it matters', 'why_it_matters'),
                           ('Uncertainty', 'uncertainty'), ('Reviewer check', 'reviewer_check')]:
            text += f'  **{label}:** {_plain(row[key])}\n'
        text += _evidence_lines(row)
        sections[kind].append((row, text))
    if sections['strength']:
        report += '# Major strengths\n\n' + '\n'.join(t for _, t in sections['strength']) + '\n'
    report += '# Directly supported concerns\n\n' + '\n'.join(t for _, t in sections['concern'])
    report += '\n# Verification prompts\n\n' + '\n'.join(t for _, t in sections['prompt'])
    report += '\n# Extraction limits\n\n' + '\n'.join('- Limit: ' + _plain(s) for s in data['extraction_limits'])
    items = sv.extract_items(report)
    ordered = [('strength', r, t) for r, t in sections['strength']] + \
              [('concern', r, t) for r, t in sections['concern']] + [('prompt', r, t) for r, t in sections['prompt']]
    # Every structured record must become exactly one parsed item, in the same
    # order and kind; zip() would otherwise drop the excess silently.
    parsed = [item.kind for item in items]
    expected = [kind for kind, _, _ in ordered]
    if parsed != expected:
        raise ValueError(
            f'Integrated appraisal presentation error: {len(ordered)} structured consideration(s) '
            f'({expected.count("strength")} strength, {expected.count("concern")} concern, {expected.count("prompt")} check) but {len(items)} parsed '
            f'report item(s) ({parsed.count("concern")} concern, {parsed.count("prompt")} check). No review was '
            'produced, so no consideration is silently discarded; the model response is kept in the review\'s request record.')
    decisions = {}
    for item, (_, row, _) in zip(items, ordered):
        decisions[item.label] = sv.Disposition(item.label, item.kind, item.text,
            verdict='unresolved', outcome='kept_unresolved', reviewer_check=row.get('reviewer_check', ''),
            note='Single integrated AI appraisal; no independent semantic verification call.')
    result = sv.VerificationResult(report, items, decisions, status='appraisal_only', scope='complete')
    return report, result


STRUCTURED_OUTPUT_ATTEMPTS = 2   # one original generation plus one bounded recovery attempt


def visual_block(transcriptions):
    """Labelled visual transcriptions for the prompt; never part of `sources`.

    `transcriptions` is a list of dicts with source, page and text. They are
    kept outside the source dictionary so that no quotation can ever be
    authenticated against a model transcription."""
    if not transcriptions:
        return ''
    parts = ['=== Visual transcriptions (model-generated readings of page images; NOT manuscript text) ===',
             rp.VISION_TRANSCRIPTION_CAUTION.strip()]
    for t in transcriptions:
        parts.append(f"--- Visual transcription of {t['source']}, PDF page {t['page'] if t['page'] is not None else 'unknown'} ---\n{t['text']}")
    return '\n\n'.join(parts)


def visual_transcriptions(name, tables):
    """Vision readings appended by the shared reader, with provenance."""
    out = []
    for page, block in tables:
        if rp.is_visual_transcription(block):
            text = str(block)
            out.append({'source': name, 'page': page, 'text': text, 'chars': len(text),
                        'sha256': hashlib.sha256(text.encode()).hexdigest(),
                        'provenance': 'model transcription of a page image (vision); unverified; PDF authoritative'})
    return out


def build_prompt(sources, extraction_notes=(), transcriptions=()):
    """The complete integrated user prompt: instructions, extraction notes,
    every source in full (primary and supplements) and any labelled visual
    transcriptions. Used both for the request and for eligibility checks, so
    a context check always measures exactly what would be sent."""
    prompt = PROMPT + '\nExtraction notes:\n' + '\n'.join(extraction_notes)
    prompt += '\n\n' + '\n\n'.join(f'=== Source: {name} ===\n{text}' for name, text in sources.items())
    visual = visual_block(list(transcriptions))
    if visual:
        prompt += '\n\n' + visual
    return prompt


@ea.stage('integrated-appraisal')
def appraise(model, tokenizer, sources, extraction_notes=(), sink=None, transcriptions=()):
    prompt = build_prompt(sources, extraction_notes, transcriptions)
    if sink is not None:
        sink['visual_transcriptions_supplied'] = [{k: t[k] for k in ('source', 'page', 'chars', 'sha256', 'provenance')}
                                                 for t in transcriptions]
    with lb.thinking(True), lb.reasoning('medium'):
        # Re-budget output only; every source character is retained. Both
        # reserves include the same medium-thinking allowance and safety margin.
        for answer_tokens in (ANSWER_TOKENS, 4000):
            budget, notes = tb.make_budget(model, tokenizer, answer_tokens)
            if budget is None:
                raise ValueError('Integrated appraisal requires defensible token counting: ' + '; '.join(notes))
            validation = budget.validate(prompt)
            fits = validation['fits']
            if sink is not None: sink['budget'] = dict(budget.receipt(), answer_tokens=answer_tokens)
            if fits:
                break
        if not fits:
            raise ValueError('The complete manuscript does not fit the integrated pathway with its output reserve. Choose the current pathway; no partial appraisal was generated.')
        # Record the measured size, as final synthesis does, so the backend's
        # recovery ceiling uses it rather than a pessimistic character estimate.
        if validation.get('prompt_tokens'): tb.note_measured_prompt(prompt, validation['prompt_tokens'])
        sampler = lb.make_sampler(temp=rp.TEMPERATURE, top_p=rp.TOP_P, top_k=rp.TOP_K,
            response_format={'type': 'json_schema', 'json_schema': {'name': 'reviewer_considerations', 'strict': True, 'schema': schema(sources)}})
        # One logical generation plus at most ONE recovery attempt with the
        # identical prompt and settings when the structured output is unusable
        # (invalid JSON, schema/shape failure, or an Instruct fallback). Every
        # attempt and its failure reason is recorded; nothing is repaired.
        recovery = {'max_attempts': STRUCTURED_OUTPUT_ATTEMPTS, 'attempts': 0, 'errors': [],
                    'recovered': False, 'policy': 'identical prompt and settings; no output repair'}
        if sink is not None:
            sink['structured_output_recovery'] = recovery
            sink['raw_outputs'] = []
        data = None
        for attempt in range(STRUCTURED_OUTPUT_ATTEMPTS):
            recovery['attempts'] = attempt + 1
            before = lb.reasoning_stats().copy()
            started = time.monotonic()
            raw = lb.generate(model, tokenizer, [{'role': 'user', 'content': prompt}],
                              max_tokens=answer_tokens, sampler=sampler)
            # Effectiveness and cost of each attempt, from the request receipt
            # where one exists (usage, finish reason) and host wall-clock time.
            receipt = ea.last_request_summary() or {}
            recovery.setdefault('attempt_costs', []).append({
                'attempt': attempt + 1, 'wall_seconds': round(time.monotonic() - started, 3),
                'prompt_tokens': (receipt.get('usage') or {}).get('prompt_tokens'),
                'completion_tokens': (receipt.get('usage') or {}).get('completion_tokens'),
                'finish_reasons': receipt.get('finish_reasons'),
                'backend_retries': lb.reasoning_stats().get('retries', 0) - before.get('retries', 0)})
            if sink is not None:
                sink['raw_output'] = raw
                sink['raw_outputs'].append(raw)
            try:
                if lb.reasoning_stats()['fallbacks'] != before['fallbacks']:
                    raise ValueError('Integrated appraisal could not finish with the requested reasoning mode')
                data = validate(json.loads(raw), sources)
                recovery['recovered'] = attempt > 0
                break
            except (ValueError, TypeError) as exc:   # json.JSONDecodeError is a ValueError
                recovery['errors'].append(f'attempt {attempt + 1}: {type(exc).__name__}: {exc}')
                if attempt + 1 >= STRUCTURED_OUTPUT_ATTEMPTS:
                    raise ValueError('Integrated appraisal output was unusable after '
                                     f'{STRUCTURED_OUTPUT_ATTEMPTS} attempts ({recovery["errors"][-1]}); '
                                     'no partial appraisal was produced.') from exc
    return data


def run_job(job_id, file_path, tmp_dir, server):
    job = server.review_jobs[job_id]
    inputs = [(file_path, Path(job['filename']).name)] + [(Path(s['path']), f"Supplement {i}: {s['name']}") for i, s in enumerate(job.get('supplements', []), 1)]
    sources, notes, transcriptions = {}, [], []
    for path, name in inputs:
        server._check_review_cancelled(job_id)
        server._add_progress(job_id, f'Reading {name} for integrated appraisal...')
        text, tables, extraction_notes = rp.load_document(path)
        if not text.strip() or rp.detect_derived_input(text):
            raise ValueError('Supply an original manuscript with usable extracted text')
        sources[name] = text
        # The reader already includes text-layer tables in text. Vision readings
        # are appended only to the table blocks, so they are passed separately,
        # labelled, and never added to `sources` (no quotation is authenticated
        # against a model transcription).
        transcriptions.extend(visual_transcriptions(name, tables))
        notes.extend(f'{name}: {n}' for n in extraction_notes)
    trace = {'job_id': job_id, 'pathway': VERSION, 'files': [], 'final_synthesis': [], 'extraction_notes': notes}
    server._add_progress(job_id, 'Appraising the complete manuscript with medium reasoning...')
    try:
        data = appraise(server.model, server.tokenizer, sources, notes, trace, transcriptions=transcriptions)
    finally:
        execution = job.get('execution')
        if isinstance(execution, dict):
            execution.setdefault('actual', {})['structured_output_recovery'] = {
                k: v for k, v in (trace.get('structured_output_recovery') or {}).items()}
            execution['actual']['visual_transcriptions_supplied'] = len(trace.get('visual_transcriptions_supplied') or [])
    server._check_review_cancelled(job_id)
    trace['integrated_appraisal'] = data
    report, result = present(data, sources)
    report = '# Reviewer assistance\n\nPathway: ' + VERSION + '\nReasoning requested: medium\n' + (f"Visual transcriptions supplied: {len(transcriptions)} (model readings of page images; unverified)\n" if transcriptions else '') + '\n' + report
    numbers = None
    if job.get('numerical_checks'):
        # Retain existing deterministic findings only for tables explicitly cited
        # by a consideration, with assumptions and original source row context.
        refs = set(re.findall(r'(?i)\bTable\s+(\d+)\b', ' '.join(json.dumps(r) for r in data['considerations'])))
        bundle = server.statistical_verification.verify_statistics(sources, manuscript_id=job_id)
        bundle['findings'] = [f for f in bundle['findings'] if str(f.get('provenance', {}).get('table')) in refs]
        numbers = bundle
        report += '\n\n' + server.statistical_verification.render(bundle)
    from human_evidence_appendix import build_evidence_cards, render_human_evidence_appendix
    job.update(text=next(iter(sources.values())), sources=sources, verification_sources=sources,
               report=report, appendix=render_human_evidence_appendix(build_evidence_cards(report)),
               source_verification={'verification': result.as_dict(), 'integrated_appraisal': data,
                   'candidate_accounting': {}, 'observation_accounting': [], 'numerical_evidence': [],
                   'deterministic_statistics': numbers}, trace=trace if job.get('development_mode') else None)
    trace['final_report'] = report
    # Same private diagnostic publisher as the existing pathway; no new download.
    try:
        job['synthesis_concern_accounting_path'] = str(server.sca.publish(trace, job_id))
    except Exception as exc:
        job['synthesis_concern_accounting_error'] = str(exc)
    lb.raise_if_identity_compromised()
    job['status'] = 'complete'
    server._add_progress(job_id, 'Integrated reviewer assistance complete.')
