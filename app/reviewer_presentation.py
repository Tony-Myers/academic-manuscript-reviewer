"""Shared display wording for cards and Markdown; stored assessments stay untouched."""
import re

CHECK_QUALIFICATION = ('These checks are suggested by the AI. Consider whether their assumptions '
                       'are appropriate before relying on them.')
EXPLANATION_QUALIFICATION = ('These explanations reflect the AI’s interpretation. Check any claims '
                             'about missing information against the manuscript.')


def check_parts(check):
    """Recognise explicit list markers, never split prose into inferred checks."""
    marker = re.compile(r'^\s*(?:[-*•]\s+|\d+[.)]\s+)(.*)$')
    lines = check.strip().splitlines()
    if not any(marker.match(line) for line in lines):
        return check, []
    items, lead = [], []
    for line in lines:
        match = marker.match(line)
        if match:
            items.append(match.group(1))
        elif items:
            items[-1] += '\n' + line
        else:
            lead.append(line)
    return '\n'.join(lead), items


DISPUTED_VERDICTS = ('correct', 'reject')


def disputed(card):
    """True when the AI verifier proposed a correction to, or objected to, the
    item, whether or not its note could be shown. A flag for the reviewer's
    attention only: the item is not judged and nothing is changed."""
    prov = card.get('provenance') or {}
    return (prov.get('model_verdict') in DISPUTED_VERDICTS
            and prov.get('application_action') != 'merged_into')


def context_items(card):
    """Translate labels only; keep original AI explanations available in audit details."""
    prefixes = {
        'Verifier on the factual premise (unverified): ': 'Why the AI raised this finding: ',
        'Verifier on the inference (unverified): ': 'What the AI concludes: ',
        'Verifier on author acknowledgement (unverified): ': 'Does the manuscript acknowledge this issue? AI assessment: ',
        "Verifier's proposed correction (unverified): ": 'Suggested correction from the AI: ',
        'Point the verifier says remains (unverified): ': 'What the AI considers unresolved: ',
        "Verifier's objection (unverified): ": 'Why the AI questions this finding: ',
        'Verifier could not settle it (unverified): ': 'What the AI could not resolve: ',
        'Application note: ': 'Evidence-check limitation: ',
    }
    items = []
    for value in (card.get('established') or []) + (card.get('uncertain') or []):
        for prefix, label in prefixes.items():
            if value.startswith(prefix):
                text = label + value[len(prefix):]
                break
        else:
            if value.startswith(('The manuscript contains the ', 'What the passages mean for the item ',
                                 "Whether the evidence justifies the item's methodological conclusion ",
                                 'A quotation (')):
                continue
            text = value
        if text not in items:
            items.append(text)
    # A correction or objection is shown in the appraisal only when its
    # quotation was located. When it was not, the reviewer would otherwise
    # see only "not settled" and never learn that the verifier disputed the
    # item. Shown here, labelled as unconfirmed; the stored record and the
    # appraisal text are unchanged.
    prov = card.get('provenance') or {}
    if disputed(card) and prov.get('application_action') not in ('kept_corrected', 'kept_disputed'):
        note = (prov.get('model_correction') or prov.get('model_reason') or '').strip()
        if note:
            text = ('The AI verifier disputed this finding, but its note is not shown in the '
                    'appraisal because its supporting quotation could not be located: ' + note)
            if text not in items:
                items.append(text)
    return items


def authentication_message(card):
    """Describe recorded matching results without rechecking or changing them."""
    groups = card.get('evidence_groups') or {}
    located = sum(len(groups.get(key) or []) for key in ('supporting', 'qualifying', 'other'))
    notice = card.get('quotation_notice')
    if notice:
        if located:
            count = f'{located} additional passages were' if located != 1 else 'One additional passage was'
            return ('The main quotation supplied by the AI could not be located as an exact passage in '
                    f'the manuscript. {count} located and '
                    + ('are' if located != 1 else 'is')
                    + ' shown below. Please assess whether ' + ('they support' if located != 1 else 'it supports')
                    + ' the finding.')
        return ('The quotations supplied by the AI could not be located as exact passages in the '
                'manuscript. Please check the finding against the original manuscript.')
    if groups.get('unverified'):
        if located:
            return ('Some quotations supplied by the AI could not be located as exact passages in the '
                    'manuscript. The located passages are shown below; please assess whether they support the finding.')
        return ('The quotations supplied by the AI could not be located as exact passages in the '
                'manuscript. Please check the finding against the original manuscript.')
    return None


def material_warnings(card):
    """Deduplicate identical notices only; retain every distinct material warning."""
    seen = {(card.get('quotation_notice') or {}).get('detail')}
    warnings = []
    for warning in card.get('warnings') or []:
        detail = warning.get('detail')
        if detail and detail not in seen:
            warnings.append(warning)
            seen.add(detail)
    return warnings


def markdown_html(text):
    """Render ordinary generated Markdown through fixed tags and escaped text.

    Deliberately excludes raw HTML/images: manuscript text is untrusted. This is
    display-only; original findings, evidence bindings and exports are untouched.
    """
    import html

    def inline(value):
        tokens = []

        def code(match):
            tokens.append('<code>' + html.escape(match[1], quote=True) + '</code>')
            return '\x00' + str(len(tokens) - 1) + '\x00'

        value = re.sub(r'`([^`]+)`', code, value.replace('\x00', ''))
        value = html.escape(value, quote=True)
        value = re.sub(r'\*\*([^*]+)\*\*|__([^_]+)__',
                       lambda m: '<strong>' + (m[1] or m[2]) + '</strong>', value)
        value = re.sub(r'\*([^*\n]+)\*', r'<em>\1</em>', value)
        value = re.sub(r'(?<!\w)_([^_\n]+)_(?!\w)', r'<em>\1</em>', value)
        return re.sub(r'\x00(\d+)\x00', lambda m: tokens[int(m[1])], value)

    lines = str(text or '').splitlines()
    result, i = [], 0
    marker = re.compile(r'^\s*(?:(?P<ul>[-*+•])\s+|(?P<ol>\d+)[.)]\s+)(.*)$')
    while i < len(lines):
        if not lines[i].strip():
            i += 1
            continue
        if lines[i].startswith('```'):
            code = []
            i += 1
            while i < len(lines) and not lines[i].startswith('```'):
                code.append(lines[i])
                i += 1
            i += 1
            result.append('<pre><code>' + html.escape('\n'.join(code)) + '</code></pre>')
            continue
        match = marker.match(lines[i])
        if match:
            tag = 'ol' if match['ol'] else 'ul'
            items = []
            while i < len(lines):
                match = marker.match(lines[i])
                if not match or ('ol' if match['ol'] else 'ul') != tag:
                    break
                item = [match[3]]
                i += 1
                while i < len(lines) and lines[i].strip() and not marker.match(lines[i]) and not lines[i].startswith('>'):
                    item.append(lines[i])
                    i += 1
                items.append('<li>' + inline('\n'.join(item)).replace('\n', '<br>') + '</li>')
            result.append('<' + tag + '>' + ''.join(items) + '</' + tag + '>')
            continue
        if lines[i].startswith('>'):
            quote = []
            while i < len(lines) and lines[i].startswith('>'):
                quote.append(re.sub(r'^> ?', '', lines[i]))
                i += 1
            result.append('<blockquote>' + inline('\n'.join(quote)).replace('\n', '<br>') + '</blockquote>')
            continue
        paragraph = [lines[i]]
        i += 1
        while i < len(lines) and lines[i].strip() and not marker.match(lines[i]) and not lines[i].startswith(('>', '```')):
            paragraph.append(lines[i])
            i += 1
        result.append('<p>' + inline('\n'.join(paragraph)).replace('\n', '<br>') + '</p>')
    return ''.join(result)


def integrated_text(text):
    """Display labels only; retain lines, quotations and AI claims verbatim.

    Legacy headings remain in stored records for parsers and audit identity.
    A located passage establishes its wording, not the accuracy of the AI's
    account of that passage or its methodological conclusion.
    """
    labels = {
        '# Directly supported concerns': '# AI-assessed problems or inconsistencies',
        '# Concerns — evidence status given for each item': '# AI-assessed problems or inconsistencies',
        '# Verification prompts': '# Potential concerns and information gaps',
        '  **Manuscript reports:**': '  **AI account of manuscript information:**',
        '  **Why it matters:**': '  **Why it matters (AI interpretation):**',
        '  **Uncertainty:**': '  **What remains uncertain (AI assessment):**',
        '  **AI classification:** established problem (not independently established).':
            '  **AI classification:** Claimed problem or inconsistency; reviewer confirmation required.',
        '  **AI classification:** potential concern (not independently established).':
            '  **AI classification:** Potential concern requiring investigation.',
        '  **AI classification:** missing information (not independently established).':
            '  **AI classification:** Information gap limiting assessment; check source availability.',
    }
    lines = []
    for line in text.splitlines(keepends=True):
        body = line.rstrip('\r\n'); ending = line[len(body):]
        for old, new in labels.items():
            if body == old or (old.endswith(':**') and body.startswith(old + ' ')):
                body = new + body[len(old):]
                break
        lines.append(body + ending)
    return ''.join(lines)


def finding_text(card):
    text = card.get('original', '')
    return integrated_text(text) if card.get('assessment_origin') == 'integrated' else text


INTEGRATED_SAFEGUARDS = (
    'Reporting gaps do not establish an ethical breach. Non-significance does not determine statistical power. '
    'Percentage denominators require source context. Non-randomisation limits causal inference; '
    'it does not establish that a causal effect is absent.')


# ---------------------------------------------------------------------------
# Integrated-pathway cards: the stored item split into its labelled fields
# ---------------------------------------------------------------------------
# The integrated appraisal stores each consideration as one Markdown item with
# one labelled line per field (integrated_appraisal.present). Display only:
# the values are returned verbatim, nothing is rewritten, and any line that is
# not recognised returns None so the card keeps its whole-item display.
INTEGRATED_FIELDS = (
    ('classification', 'AI classification'),
    ('account', 'Manuscript reports'),
    ('why', 'Why it matters'),
    ('uncertainty', 'Uncertainty'),
    ('check', 'Reviewer check'),
)
_ITEM_MARKER = re.compile(r'^\s*-\s*(Concern|Check):\s*(.+?)\s*$')

INTEGRATED_EVIDENCE_PROVENANCE = (
    'These passages were located in the extracted manuscript text. Location confirms the wording only; '
    'it does not confirm the AI account or methodological interpretation. Which passage shows what, and '
    'what they mean together, is the AI’s account above. You remain responsible for assessing the concern.')
INTEGRATED_INTERPRETATION_NOTE = ('AI-generated; original wording and classification unchanged. '
                                  'The complete item is kept under “Detailed AI record”.')


def integrated_fields(card):
    """Labelled fields of an integrated card's stored item, or None."""
    if card.get('assessment_origin') != 'integrated':
        return None
    lines = [line for line in (card.get('original') or '').splitlines() if line.strip()]
    if not lines:
        return None
    match = _ITEM_MARKER.match(lines[0])
    if not match:
        return None
    fields = {'marker': match[1], 'question': match[2], 'evidence_lines': [], 'evidence_warnings': []}
    for line in lines[1:]:
        body = line.strip()
        for key, label in INTEGRATED_FIELDS:
            prefix = f'**{label}:**'
            if body.startswith(prefix):
                if key in fields:
                    return None
                fields[key] = body[len(prefix):].strip()
                break
        else:
            if body.startswith('Evidence warning ('):
                fields['evidence_warnings'].append(body)
            elif body.startswith('Evidence ('):
                fields['evidence_lines'].append(body)
            else:
                return None
    if not all(fields.get(key) for key, _ in INTEGRATED_FIELDS):
        return None
    # The same display label the whole-item view uses; the stored value is kept.
    shown = integrated_text('  **AI classification:** ' + fields['classification'])
    fields['classification_display'] = shown.split(':** ', 1)[1].strip()
    return fields


# ---------------------------------------------------------------------------
# Limited integrated appraisal: a notice computed from the saved card set
# ---------------------------------------------------------------------------
# Display only. Nothing is stored, and the AI output and reviewer decisions are
# unchanged; saved reviews show the notice without regeneration.
LIMITED_APPRAISAL_MAX = 2


def limited_appraisal_notice(card_set):
    """The notice for an integrated appraisal with LIMITED_APPRAISAL_MAX or
    fewer considerations, or None."""
    if (card_set or {}).get('verification_status') != 'appraisal_only':
        return None
    count = len(card_set.get('cards') or [])
    if count > LIMITED_APPRAISAL_MAX:
        return None
    noun = 'consideration' if count == 1 else 'considerations'
    return (f'Limited AI appraisal: the integrated AI appraisal returned {count} {noun}; it was asked for '
            'four to eight where warranted. This describes the AI output, not the manuscript, and does not '
            'by itself show that the appraisal is incomplete. The AI overview in the Critical Appraisal may '
            'describe concerns that were not developed into evidence cards. The absence of further cards does '
            'not establish the absence of methodological problems.')
