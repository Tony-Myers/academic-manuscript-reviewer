"""Lossless bounded passage fragments. No authentication text is rewritten."""
import re


def bounded_blocks(blocks, budget):
    """Return exact source substrings, preserving pages and whole numerical rows.

    Oversized atomic numeric rows/tokens remain capacity exclusions rather than
    being turned into misleading partial cells. Fragments are literal source
    slices; whitespace trimming does not reconstruct words or values.
    """
    result, excluded, seen = [], [], set()
    budget = max(0, int(budget))

    def emit(page, text):
        text = text.strip()
        if text and (page, text) not in seen:
            seen.add((page, text)); result.append((page, text))

    for page, body in blocks:
        pending = ''
        for line in body.splitlines(keepends=True):
            if len(line.strip()) <= budget and budget:
                if len(pending + line) > budget:
                    emit(page, pending); pending = ''
                pending += line
                continue
            emit(page, pending); pending = ''
            line = line.strip()
            if not line:
                continue
            # A row can contain several cells; splitting it is not a reading.
            atomic_row = any(mark in line for mark in ('|', '\t', '±'))
            if not budget or atomic_row:
                excluded.append((page, line)); continue
            # Sentence boundaries never split a decimal point. Every fragment
            # remains a literal substring of the source.
            sentences = re.split(r'(?<=[.!?])\s+(?=[A-Z“"(])', line)
            for sentence in sentences:
                while len(sentence) > budget:
                    cut = max(sentence.rfind(' ', 0, budget + 1),
                              sentence.rfind('\t', 0, budget + 1))
                    if cut <= 0:
                        token = re.match(r'\S+', sentence).group()
                        if re.search(r'\d', token):
                            excluded.append((page, token))
                            sentence = sentence[len(token):].lstrip()
                            continue
                        cut = budget  # Long unbroken prose, never a number.
                    emit(page, sentence[:cut]); sentence = sentence[cut:].lstrip()
                emit(page, sentence)
        emit(page, pending)
    return result, excluded
