"""Read-only presentation of manuscript question checks. No model or appraisal changes."""
import re
import quote_match as qm
import manuscript_checks as checks


def present(answer, problems, sources, quotes):
    manuscript = qm.Manuscript(sources)
    located, states, possible = [], [], []
    for quote in dict.fromkeys(quotes):
        if len(quote.split()) < 4 and not re.search(r'\d', quote):
            continue
        match = qm.classify(quote, manuscript)
        if match.state == qm.EXACT:
            located.append(quote)
            states.append('Exact quotation located in the extracted manuscript text.')
            continue
        # Ellipses denote separate quotations, never one continuous passage.
        fragments = [s.strip(' []') for s in re.split(r'\[?\s*(?:\.\s*\.\s*\.|…)\s*\]?', quote)]
        if len(fragments) > 1 and all(len(f.split()) >= 4 and qm.classify(f, manuscript).state == qm.EXACT for f in fragments):
            located.extend(fragments)
            states.append('Separately located quotations are shown below. The text between them and the connection made by the answer have not been verified.')
            continue
        near = checks.nearest_sentence(quote, '\n\n'.join(sources.values()))
        if near:
            states.append('A possible supporting passage was found and requires inspection. The quotation was not located exactly; support is not established.')
            possible.append(near[2])
        else:
            states.append('Supporting evidence for a quotation could not be located in the extracted manuscript text. Check the original manuscript.')
    if not states:
        if re.search(r"\b(?:not (?:specified|reported|described|stated|found)|does not (?:specify|report|describe|state)|could not (?:find|locate)|no (?:explicit |clear )?(?:statement|information|description))\b", answer, re.I):
            states.append('Search outcome: the answer reports that it could not locate an explicit statement addressing the question. This is not proof that the information is absent; inspect the manuscript and relevant supplements.')
        else:
            states.append('No checkable quotation was supplied. The answer has not been anchored to a located manuscript passage.')
    if problems:
        states.append('The documentary check raised warnings; inspect the matching details before relying on this answer.')
    states.append('Locating words does not verify the interpretation or establish that a claim is true. Extracted text can differ from the PDF.')
    return {'check': '\n\n' + '\n\n'.join(dict.fromkeys(states)),
            'check_details': '\n'.join('- ' + p for p in problems),
            'located_quotes': list(dict.fromkeys(located)),
            'possible_passages': list(dict.fromkeys(possible))}
