"""Independent evidence dimensions. Located wording never validates an inference.

Additive presentation schema; historical review records are not rewritten.
"""
import quote_match as qm


def dimensions(original_quotes, sources, passages=(), conflicts=()):
    checks = [qm.classify(q, qm.Manuscript(sources or {})).state for q in original_quotes]
    if conflicts:
        source = 'conflicting_extraction'
    elif checks:
        source = 'authenticated' if all(c == qm.EXACT for c in checks) else 'not_authenticated'
    else:
        source = 'not_checked'
    roles = {p.get('role') for p in passages if p.get('status') == 'located'
             and p.get('role_basis') == "the verifier's reading"}
    relation = ('contradictory_evidence' if 'contradicts' in roles else
                'partially_relevant' if 'qualifies' in roles else
                'directly_relevant' if 'supports' in roles else 'relationship_not_established')
    def dim(state, basis):
        return {'state': state, 'label': state.replace('_', ' ').capitalize(), 'basis': basis}
    return {
        'source_authentication': dim(source, 'Every quotation in the original finding is checked using the shared token-preserving matcher. Numbers alone do not authenticate a comparison.'),
        'evidence_relationship': dim(relation, "Located passage roles are the AI verifier's unverified interpretation; no role is inferred from quotation authentication or a general supported verdict."),
        'methodological_assessment': dim('not_assessed', 'No independent methodological assessment is recorded. A verifier verdict or authenticated quotation does not establish correctness.'),
    }


def conflict_applies(text, record, difference):
    """Require contextual identity, never a shared decimal alone.

    A full row label is required for a candidate association, not proof
    of the same contrast. Conflicting explicit tables or pages block it.
    """
    import re
    tables = re.findall(r'(?i)\btable\s+(\d+)\b', text)
    table = str(record.get('table'))
    if tables and table not in tables: return False
    row = tuple(t.text for t in qm.tokens(difference.get('row') or ''))
    words = tuple(t.text for t in qm.tokens(text))
    row_hit = bool(row) and any(words[i:i+len(row)] == row for i in range(len(words)-len(row)+1))
    pages = re.findall(r'(?i)\b(?:page|p\.)\s*(\d+)\b', text)
    if pages and str(record.get('physical_page')) not in pages: return False
    return row_hit
