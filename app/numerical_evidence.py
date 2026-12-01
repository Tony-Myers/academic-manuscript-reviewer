"""Conservative text/Vision representation comparison. Never corrects manuscript data.

Matching source/page/table/row names is an alignment hint, not proof of the
same statistical contrast. Both readings remain available with their provenance.
"""
from __future__ import annotations
import json
import re
import quote_match as qm

_TABLE = re.compile(r'(?mi)^\s*(?:#{1,6}\s*)?(?:Label:\s*)?Table\s+(\d+)\b[^\n]*')
_PAGE = re.compile(r'\[Page\s+(\d+)\]')


def _tables(text):
    matches = list(_TABLE.finditer(text))
    return [(m.group(1), text[m.start():matches[i+1].start() if i+1 < len(matches) else len(text)].strip())
            for i, m in enumerate(matches)]


def _rows(text):
    result = {}
    for line in text.splitlines():
        ts = [t.text for t in qm.tokens(line)]
        numeric = next((i for i, t in enumerate(ts) if re.search(r'\d', t)), None)
        if numeric is None or numeric == 0: continue
        label = ' '.join(t for t in ts[:numeric] if re.search(r'[^\W\d_]', t))
        if not label or label.startswith(('table', 'page', 'label', 'source')): continue
        values = [t for t in ts[numeric:] if re.search(r'\d', t) or t in ('<', '>', '=', '≤', '≥', '±', '%')]
        result.setdefault(label, []).append(values)
    return result


def compare(source_text, table_blocks, source='manuscript'):
    pages = {}
    markers = list(_PAGE.finditer(source_text))
    for i, m in enumerate(markers):
        pages[int(m.group(1))] = source_text[m.end():markers[i+1].start() if i+1 < len(markers) else len(source_text)]
    result = []
    for page, block in table_blocks:
        if not ('Source: vision' in block or getattr(block, 'source_kind', None) == 'vision'):
            continue
        # Never infer a physical page from a table's order.
        page_match = re.search(r'(?mi)^Page:\s*(\d+)\s*$', block)
        physical_page = int(page_match[1]) if page_match else page
        text_tables = {}
        for label, text in _tables(pages.get(physical_page, '')):
            text_tables.setdefault(label, []).append(text)
        visual_tables = _tables(block)
        if not visual_tables:
            visual_tables = [(None, str(block))]
        for label, visual in visual_tables:
            candidates = text_tables.get(label, [])
            text = candidates[0] if len(candidates) == 1 else None
            differences = []
            if text:
                left, right = _rows(text), _rows(visual)
                for row in sorted(set(left) & set(right)):
                    if len(left[row]) == len(right[row]) == 1 and left[row][0] != right[row][0]:
                        differences.append({'row': row, 'text_tokens': left[row][0], 'vision_tokens': right[row][0]})
                state = 'unresolved_difference' if differences else 'no_aligned_difference_detected'
                # No detection does not establish that every cell agrees.
            else:
                state = 'alignment_unavailable'
            result.append({'source': source, 'physical_page': physical_page, 'table': label,
                'state': state, 'differences': differences,
                'text': {'origin': 'PDF text extraction', 'representation': text},
                'vision': {'origin': 'model transcription of page image', 'representation': visual},
                'authority': 'Neither representation selected as correct; check original PDF and comparison context.'})
    return result


def prompt(records, budget=5000):
    disputed = [r for r in records if r['state'] == 'unresolved_difference']
    if not disputed: return ''
    intro = ('\nUnresolved PDF-text / Vision numerical differences. Both readings are provisional; '
             'neither has been selected as correct. Match outcome, group, time point, contrast and '
             'declared significance threshold before interpreting a difference. Do not replace text '
             'values with Vision values or assert a manuscript error. Preserve a worthwhile question '
             'for human PDF checking when unresolved.\n')
    parts = [intro]; used = len(intro)
    for r in disputed:
        pair = json.dumps(r, ensure_ascii=False)
        if used + len(pair) <= budget:
            parts.append(pair); used += len(pair)
        else:
            parts.append('BOTH_READINGS_NOT_SUPPLIED_CONTEXT_LIMIT: source=' + str(r['source']) +
                         ' page=' + str(r['physical_page']) + ' table=' + str(r['table']) +
                         '. Do not resolve this disagreement from only one representation.')
    return '\n'.join(parts)


def difference_kind(text_tokens, vision_tokens):
    """Describe how two readings differ, without choosing one."""
    t, v = list(text_tokens or []), list(vision_tokens or [])
    def subsequence(short, long):
        it = iter(long)
        return all(x in it for x in short)
    if sorted(t) == sorted(v):
        return 'same values in a different order (possible layout artefact; unresolved)'
    if t and v and (subsequence(t, v) or subsequence(v, t)):
        return ('one reading contains only part of the other\'s values on this row '
                '(possible line-wrap/layout artefact; unresolved)')
    return 'values differ (potentially substantive; unresolved)'


def prompt_compact(records):
    """Same qualifications as prompt(), one line per differing row.

    Both readings' tokens, page, table and row are kept; full representations
    remain in the stored records and exports. No reading is selected.
    """
    disputed = [r for r in records if r['state'] == 'unresolved_difference']
    if not disputed: return ''
    lines = ['\nUnresolved PDF-text / Vision numerical differences. Both readings are provisional; '
             'neither has been selected as correct and neither has been checked against the original PDF. '
             'Do not replace text values with Vision values or assert a manuscript error; preserve a worthwhile '
             'question for human PDF checking when unresolved.']
    for r in disputed:
        for d in r.get('differences') or []:
            lines.append(f"- {r.get('source')} p.{r.get('physical_page')} Table {r.get('table')}, row \"{d.get('row')}\": "
                         f"PDF text {' '.join(d.get('text_tokens') or []) or '(no values)'} | "
                         f"Vision {' '.join(d.get('vision_tokens') or []) or '(no values)'} | "
                         f"{difference_kind(d.get('text_tokens'), d.get('vision_tokens'))}")
    return '\n'.join(lines)


def summary(records):
    disputed = [r for r in records if r['state'] == 'unresolved_difference']
    if not disputed: return ''
    return ('> **Unresolved PDF-text / Vision numerical differences:** ' + str(len(disputed)) +
            ' table reading(s) differ. Neither reading is authenticated by agreement alone; '
            'check the original PDF and comparison context before using the values. '
            'Both representations and their provenance are retained in the verification JSON.\n\n')
