"""Integrated-pathway eligibility, assessed before a review starts (no inference).

The integrated pathway sends the complete manuscript, every supplement, the
instructions, the extraction notes and any Vision transcriptions in one request,
with the medium-thinking allowance, the answer reserve and the safety margin
set aside. It never truncates or omits anything; a manuscript that does not
fit is refused. This module tells the reviewer in advance which of four states
applies, using the same prompt builder and token budget the pathway uses:

  confirmed     the complete prompt fits (exact Vision outcome known, or the
                largest possible Vision addition still fits)
  provisional   the prompt without Vision transcriptions fits, but the pages
                Vision would read could add enough text to exceed the context
  ineligible    the prompt exceeds the context even without Vision text and at
                the smaller answer reserve the pathway allows
  undetermined  defensible token counting is unavailable

The documents are read with Vision off, in a separate thread, so no image is
sent and the review's evidence ledger is not touched. Pages that Vision would
read are selected with the reader's own (model-free) selection rules. No
model is called; token counting uses the configured counter (the tokenizer
endpoint or the local replica), as the pathway itself does.

Nothing here changes the default pathway or switches pathways.
"""
from __future__ import annotations

import hashlib
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

SCHEMA_VERSION = 1
CONFIRMED, PROVISIONAL, INELIGIBLE, UNDETERMINED = "confirmed", "provisional", "ineligible", "undetermined"
STATE_NAMES = {
    CONFIRMED: "Confirmed: the complete prompt fits within the context and its reserves",
    PROVISIONAL: "Provisional: fits without Vision text; the pages Vision reads may change the outcome",
    INELIGIBLE: "Ineligible: the complete prompt exceeds the context",
    UNDETERMINED: "Undetermined: token counting is unavailable, so eligibility cannot be assessed",
}
# The pathway's answer reserves, in the order it tries them (integrated_appraisal.appraise).
ANSWER_RESERVES = (6000, 4000)
# Each Vision page transcription is generated within this many tokens
# (llm_backend.describe_image default, used by the reader).
TRANSCRIPTION_TOKENS = 4000
# Allowance for extraction notes that differ when Vision reads pages (per document).
VISION_NOTE_ALLOWANCE_TOKENS = 200

VISION_OFF_NOTE = "vision was off, so no table was re-read from its page image"
VISION_NONE_DAMAGED_NOTE = "vision was on and no extracted table looked damaged, so none was re-read"
VISION_NOTHING_SELECTABLE_NOTE = ("vision was on, but no table was extracted and no PDF page could be selected "
                                  "for visual inspection")
VISION_NO_BACKEND_NOTE = "table images were not read: no llama-server backend in use"


# ---------------------------------------------------------------------------
# Reading (Vision off) and model-free page selection
# ---------------------------------------------------------------------------

def _read(path: Path):
    """Read one document with Vision off, in its own thread (fresh evidence context)."""
    import review_pipeline as rp
    box: Dict[str, object] = {}

    def work():
        try:
            with rp.vision(False):
                box["result"] = rp.load_document(path)
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    thread = threading.Thread(target=work, name="integrated-eligibility-read", daemon=True)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]  # type: ignore[misc]
    return box["result"]


def vision_pages(path: Path, text: str, tables: Sequence[Tuple[int, str]]) -> Dict[int, str]:
    """Pages the reader would send to Vision, by its own rules; no image is rendered or sent."""
    import review_pipeline as rp
    if path.suffix.lower() != ".pdf":
        return {}
    wanted: Dict[int, str] = {}
    for _page, block in tables:
        if "Source: vision" in block:
            continue
        reason = rp.table_looks_damaged(block)
        page = rp._page_of_block(block)
        if reason and page and page not in wanted:
            wanted[page] = reason
    extracted = {rp._page_of_block(block) for _, block in tables}
    fallback = rp._vision_fallback_pages(text, extracted)
    rotated = rp._rotated_text_pages(path, extracted)
    combined = {p: r for p, r in fallback.items() if r.startswith("table caption")}
    for p, r in rotated.items():
        combined.setdefault(p, r)
    for p, r in fallback.items():
        combined.setdefault(p, r)
    if not tables and not combined:
        try:
            import pypdfium2 as pdfium
            document = pdfium.PdfDocument(str(path))
            try:
                combined = {p: "bounded initial-page probe; no reliable text selection cues"
                            for p in range(1, min(2, len(document)) + 1)}
            finally:
                document.close()
        except Exception:  # noqa: BLE001
            pass
    for p, r in combined.items():
        wanted.setdefault(p, r)
    return wanted


def _vision_note(pages: Dict[int, str], tables) -> str:
    if pages:
        return ""
    return VISION_NONE_DAMAGED_NOTE if tables else VISION_NOTHING_SELECTABLE_NOTE


# ---------------------------------------------------------------------------
# Budget
# ---------------------------------------------------------------------------

def default_budget_factory(model, tokenizer) -> Callable[[int], object]:
    """The pathway's own budget (medium thinking, actual context, safety margin)."""
    import llm_backend as lb
    import token_budget as tb

    def factory(answer_tokens: int):
        with lb.thinking(True), lb.reasoning("medium"):
            budget, notes = tb.make_budget(model, tokenizer, answer_tokens)
        if budget is None:
            raise LookupError("; ".join(notes) or "no token counter available")
        return budget
    return factory


def _receipt(budget, validation: dict, answer_tokens: int) -> dict:
    return {"answer_reserve_tokens": answer_tokens,
            "context_window": budget.context, "context_source": budget.context_source,
            "max_request_tokens": budget.request_tokens,
            "reasoning_allowance_tokens": budget.request_tokens - answer_tokens,
            "safety_margin_tokens": budget.safety,
            "prompt_cap_tokens": budget.prompt_cap,
            "prompt_tokens": validation.get("prompt_tokens"),
            "prompt_tokens_exact": bool(validation.get("exact")),
            "counting_method": validation.get("method"),
            "headroom_tokens": budget.prompt_cap - int(validation.get("prompt_tokens") or 0)}


# ---------------------------------------------------------------------------
# Assessment
# ---------------------------------------------------------------------------

def assess(inputs: Sequence[Tuple[Path, str]], vision_requested: bool, model=None, tokenizer=None, *,
           budget_factory: Optional[Callable[[int], object]] = None,
           vision_backend_available: Optional[bool] = None,
           reader: Optional[Callable] = None) -> dict:
    """Eligibility of the integrated pathway for these inputs.

    inputs: (path, source name) in pathway order, the manuscript first, then
    supplements named "Supplement i: name" as integrated_appraisal.run_job does.
    """
    import integrated_appraisal as ia
    import review_pipeline as rp
    reader = reader or _read
    if vision_backend_available is None:
        try:
            import llm_backend as lb
            vision_backend_available = bool(lb.vision_available())
        except Exception:  # noqa: BLE001
            vision_backend_available = False
    vision_effective = bool(vision_requested) and bool(vision_backend_available)

    sources: Dict[str, str] = {}
    notes: List[str] = []
    documents: List[dict] = []
    pages_total: List[Tuple[str, int, str]] = []
    for path, name in inputs:
        path = Path(path)
        text, tables, read_notes = reader(path)
        if not text.strip() or rp.detect_derived_input(text):
            return _result(UNDETERMINED, "A document has no usable extracted text; the pathway would refuse it.",
                           vision_requested, vision_effective, documents, [], None, None, None)
        sources[name] = text
        doc_notes = [n for n in read_notes if n != VISION_OFF_NOTE]
        pages = vision_pages(path, text, tables) if vision_effective else {}
        if path.suffix.lower() == ".pdf":
            if not vision_requested:
                doc_notes.append(VISION_OFF_NOTE)
            elif not vision_backend_available:
                doc_notes.append(VISION_NO_BACKEND_NOTE)
            elif not pages:
                doc_notes.append(_vision_note(pages, tables))
        notes.extend(f"{name}: {n}" for n in doc_notes)
        pages_total.extend((name, p, r) for p, r in pages.items())
        documents.append({"source": name, "file": path.name, "chars": len(text),
                          "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                          "vision_pages_selected": sorted(pages)})

    max_pages = max(0, int(getattr(rp, "MAX_VISION_PAGES", 6)))
    vision_queue = pages_total[:max_pages]
    prompt = ia.build_prompt(sources, notes, [])
    factory = budget_factory or default_budget_factory(model, tokenizer)

    validations = []
    try:
        for answer_tokens in ANSWER_RESERVES:
            budget = factory(answer_tokens)
            validation = budget.validate(prompt)
            receipt = _receipt(budget, validation, answer_tokens)
            if vision_queue:
                header = ia.visual_block([{"source": n, "page": p, "text": ""} for n, p, _r in vision_queue])
                per_page = ("[TABLE_START]\nSource: vision\nPage: 000\nNote: read from the page image "
                            "(selection reason). Any available text-layer evidence is retained separately.\n"
                            + rp.VISION_TRANSCRIPTION_CAUTION + "\n[TABLE_END]")
                worst_extra = (budget.count(header) + len(vision_queue) * (TRANSCRIPTION_TOKENS + budget.count(per_page))
                               + VISION_NOTE_ALLOWANCE_TOKENS * len(documents))
                receipt["vision_worst_case_extra_tokens"] = worst_extra
                receipt["fits_with_worst_case_vision"] = receipt["prompt_tokens"] + worst_extra <= budget.prompt_cap
            receipt["fits_without_vision_text"] = bool(validation.get("fits"))
            validations.append(receipt)
            if validation.get("fits") and (not vision_queue or receipt["fits_with_worst_case_vision"]):
                break
    except LookupError as exc:
        return _result(UNDETERMINED, f"Token counting is unavailable ({exc}); eligibility cannot be assessed.",
                       vision_requested, vision_effective, documents, vision_queue, None, validations, prompt)

    confirmed = [v for v in validations if v["fits_without_vision_text"]
                 and (not vision_queue or v["fits_with_worst_case_vision"])]
    base_fits = [v for v in validations if v["fits_without_vision_text"]]
    # An estimated (inflated) count can only err towards "does not fit". When
    # the uninflated estimate would fit, exclusion is not established.
    last = validations[-1] if validations else {}
    estimate_only = (not base_fits and last and not last.get("prompt_tokens_exact")
                     and int(last["prompt_tokens"] / (1 + _inflation())) <= last["prompt_cap_tokens"])
    if confirmed:
        v = confirmed[0]
        why = (f"The complete prompt ({v['prompt_tokens']:,} tokens) fits within the prompt limit of "
               f"{v['prompt_cap_tokens']:,} with the {v['answer_reserve_tokens']:,}-token answer reserve")
        if vision_queue:
            why += (f", including the largest possible Vision transcription of {len(vision_queue)} page(s) "
                    f"({v['vision_worst_case_extra_tokens']:,} tokens)")
        state, chosen = CONFIRMED, v
        why += "."
    elif base_fits:
        v = base_fits[0]
        state, chosen = PROVISIONAL, v
        why = (f"Without Vision text the prompt ({v['prompt_tokens']:,} tokens) fits within {v['prompt_cap_tokens']:,}, "
               f"but Vision would read {len(vision_queue)} page(s), which could add up to "
               f"{v['vision_worst_case_extra_tokens']:,} tokens. Eligibility is confirmed only once Vision has run; "
               "if the transcriptions do not fit, the pathway stops without producing a partial appraisal.")
    elif estimate_only:
        v = last
        state, chosen = PROVISIONAL, v
        why = (f"The estimated prompt ({v['prompt_tokens']:,} tokens, {v['counting_method']}, which overestimates "
               f"by design) is just above the prompt limit of {v['prompt_cap_tokens']:,}. The exact count made when "
               "the review runs decides; if the prompt does not fit, the pathway stops without a partial appraisal.")
    else:
        v = validations[-1]
        state, chosen = INELIGIBLE, v
        why = (f"The complete prompt ({v['prompt_tokens']:,} tokens"
               + (", before any Vision text" if vision_queue else "")
               + f") exceeds the prompt limit of {v['prompt_cap_tokens']:,} even with the smallest answer reserve "
               f"the pathway allows ({v['answer_reserve_tokens']:,}). Use the Established review (multi-stage); nothing is truncated or omitted.")
    if chosen and chosen.get("answer_reserve_tokens") == min(ANSWER_RESERVES) and state != INELIGIBLE:
        why += (f" This depends on the reduced {min(ANSWER_RESERVES):,}-token answer reserve, which the pathway "
                f"already uses when the {max(ANSWER_RESERVES):,}-token reserve does not fit; the budget policy is unchanged.")
    if chosen:
        why += " " + counting_basis(chosen)["sentence"]
    return _result(state, why, vision_requested, vision_effective, documents, vision_queue, chosen, validations, prompt)


def counting_basis(receipt: Optional[dict]) -> dict:
    """Whether the decision rests on an exact server-tokenizer count or a conservative estimate."""
    if receipt and receipt.get("prompt_tokens_exact"):
        return {"basis": "exact", "label": "exact server-tokenizer count",
                "sentence": ("Determined with an exact count from the model server's tokenizer, chat template "
                             "included.")}
    method = (receipt or {}).get("counting_method") or "no counter"
    return {"basis": "estimate", "label": "conservative token estimate",
            "sentence": (f"Based on a conservative token estimate ({method}: counts inflated by "
                         f"{_inflation():.0%} plus a fixed chat-template allowance), not an exact server-tokenizer "
                         "count. The exact count made when the review runs is authoritative.")}


def _result(state, explanation, vision_requested, vision_effective, documents, vision_queue, chosen, validations, prompt):
    return {
        "schema_version": SCHEMA_VERSION,
        "state": state,
        "state_name": STATE_NAMES[state],
        "explanation": explanation,
        "vision_requested": bool(vision_requested),
        "vision_effective": bool(vision_effective),
        "vision_pages_selected": [{"source": n, "page": p, "reason": r} for n, p, r in (vision_queue or [])],
        "documents": documents,
        "budget": chosen,
        "counting": {k: v for k, v in counting_basis(chosen).items() if k != "sentence"} if chosen else None,
        "reduced_answer_reserve": bool(chosen and chosen.get("answer_reserve_tokens") == min(ANSWER_RESERVES)
                                       and state != INELIGIBLE),
        "state_label": (STATE_NAMES[state].split(":")[0]
                        + (f" ({counting_basis(chosen)['label']}" if chosen and state != UNDETERMINED else "")
                        + ("; reduced answer reserve" if chosen and chosen.get("answer_reserve_tokens") == min(ANSWER_RESERVES)
                           and state not in (INELIGIBLE, UNDETERMINED) else "")
                        + (")" if chosen and state != UNDETERMINED else "")),
        "validations": validations or [],
        "prompt_chars": len(prompt) if prompt else None,
        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest() if prompt else None,
        "method": ("integrated_appraisal.build_prompt with the documents read with Vision off; "
                   "token_budget.make_budget under medium thinking at the configured context; "
                   "no model inference, truncation or omission"),
        "policy": {"default_pathway_changed": False, "automatic_pathway_switch": False,
                   "answer_reserves_tried": list(ANSWER_RESERVES),
                   "vision_transcription_tokens_per_page": TRANSCRIPTION_TOKENS},
    }


def _inflation() -> float:
    try:
        import token_budget as tb
        return float(getattr(tb, "LOCAL_INFLATION", 0.0))
    except Exception:  # noqa: BLE001
        return 0.0


def input_key(paths: Sequence[Path], vision_requested: bool) -> str:
    """Cache key: input bytes plus the Vision request."""
    h = hashlib.sha256(b"eligibility-v1\x00" + (b"1" if vision_requested else b"0"))
    for p in paths:
        h.update(b"\x00")
        h.update(Path(p).read_bytes())
    return h.hexdigest()
