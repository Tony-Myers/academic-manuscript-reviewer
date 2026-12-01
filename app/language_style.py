"""Language of the application's own wording.

The model writes the application's appraisals, answers and checks in British
English. Quotations are evidence, not the application's wording: quotation
authentication matches them character by character against the manuscript,
so they are always copied exactly as written, whatever their spelling.
Bibliographic details are checked against Crossref and OpenAlex and are kept
exactly as published.
"""

BRITISH_ENGLISH_RULE = (
    "Write your own wording in British English spelling (for example randomised, "
    "analyse, behaviour, modelling, organisation). Copy any quotation from the "
    "manuscript exactly as written, including American or other spellings: never "
    "change the spelling of quoted text."
)

BIBLIOGRAPHIC_RULE = (
    BRITISH_ENGLISH_RULE + " Keep reference titles, author names, journal names "
    "and DOIs exactly as published."
)
