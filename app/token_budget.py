"""
token_budget.py -- token-calibrated prompt budgets for final synthesis.

The previous final-synthesis budget converted the context window to characters
at a fixed 3.2 characters per token and also subtracted a 3,000-token
"generation headroom" on top of a ``max_tokens`` that already contains the
answer and the thinking allowance. This module measures tokens instead and
keeps one explicit, documented reservation for each purpose:

    prompt_tokens (template included) + max_request_tokens + safety_margin
        <= context_window

* ``max_request_tokens`` is exactly what the request will ask for: the stage's
  output allowance plus the thinking allowance when thinking is on. Neither is
  changed here.
* ``safety_margin`` (QWEN_CONTEXT_SAFETY_TOKENS, default 1,000, minimum 256)
  absorbs counting error and server-side insertions.
* Template overhead is measured exactly when the server's own chat template is
  available (llama-server ``/apply-template`` + ``/tokenize``); otherwise a
  documented allowance (QWEN_TEMPLATE_OVERHEAD_TOKENS, default 256) is added.

Counting methods, most reliable first (QWEN_TOKEN_COUNTER=auto|native|local|none):

1. ``native``: llama-server ``/tokenize`` (and ``/apply-template`` for the whole
   prompt). Exact for the served model. These endpoints tokenise only; they run
   no inference and are called without the evidence ledger, so they are not
   counted as model requests. Each call is recorded in the budget receipt.
2. ``tokenizer``: a real in-process tokenizer with ``encode`` (MLX backends).
3. ``local``: the GGUF vocabulary replica in ``bpe_tokenizer`` (the served
   model's own GGUF, or QWEN_LOCAL_TOKENIZER_VOCAB). Treated as an estimate:
   counts are inflated by 3% and the template allowance is always added.
4. none: the caller must fall back to the previous character budget and record
   that it did so. A fixed ratio is never used silently.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

DEFAULT_CONTEXT = 32768
DEFAULT_SAFETY_TOKENS = 1000
MIN_SAFETY_TOKENS = 256
DEFAULT_TEMPLATE_TOKENS = 256
LOCAL_INFLATION = 0.03

MODE_TOKENS = "tokens"
MODE_LEGACY = "legacy"


def budget_mode() -> str:
    """QWEN_FINAL_BUDGET=tokens (default) or legacy (previous character budget)."""
    value = (os.environ.get("QWEN_FINAL_BUDGET") or MODE_TOKENS).strip().lower()
    return MODE_LEGACY if value == MODE_LEGACY else MODE_TOKENS


def counter_preference() -> str:
    value = (os.environ.get("QWEN_TOKEN_COUNTER") or "auto").strip().lower()
    return value if value in ("auto", "native", "local", "none") else "auto"


def safety_tokens() -> int:
    try:
        value = int(os.environ.get("QWEN_CONTEXT_SAFETY_TOKENS", DEFAULT_SAFETY_TOKENS))
    except ValueError:
        value = DEFAULT_SAFETY_TOKENS
    return max(MIN_SAFETY_TOKENS, value)


def template_allowance() -> int:
    try:
        value = int(os.environ.get("QWEN_TEMPLATE_OVERHEAD_TOKENS", DEFAULT_TEMPLATE_TOKENS))
    except ValueError:
        value = DEFAULT_TEMPLATE_TOKENS
    return max(64, value)


class CountingUnavailable(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Counters
# ---------------------------------------------------------------------------

class Counter:
    """count_text(): tokens of a text fragment (never under the method's own count).
    count_prompt(): tokens of the complete templated request, and whether the
    template was measured rather than allowed for."""
    method = "none"
    exact = False
    template_measured = False

    def __init__(self) -> None:
        self.calls = 0
        self._cache: Dict[str, int] = {}
        self._lock = threading.Lock()

    def _raw(self, text: str) -> int:
        raise NotImplementedError

    def count_text(self, text: str) -> int:
        if not text:
            return 0
        key = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        value = self._raw(text)
        with self._lock:
            self._cache[key] = value
        return value

    def count_prompt(self, user_text: str, template_kwargs: Dict[str, Any]) -> Tuple[int, bool]:
        return self.count_text(user_text) + template_allowance(), False

    def describe(self) -> Dict[str, Any]:
        return {"method": self.method, "exact": self.exact, "calls": self.calls}


class NativeCounter(Counter):
    """llama-server tokenisation endpoints; exact for the served model."""
    method = "native_llama_server_tokenize"
    exact = True
    template_measured = True

    def __init__(self, base_url: str, timeout: float = 30.0) -> None:
        super().__init__()
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _post(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        # Deliberately not routed through the evidence ledger: tokenisation is
        # not a model request. The budget receipt records each call.
        self.calls += 1
        request = urllib.request.Request(f"{self.base_url}{path}", data=json.dumps(payload).encode("utf-8"),
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise CountingUnavailable(f"{path}: {type(exc).__name__}: {exc}") from exc

    def _tokenize(self, text: str, add_special: bool) -> int:
        reply = self._post("/tokenize", {"content": text, "add_special": add_special, "parse_special": True})
        tokens = reply.get("tokens")
        if not isinstance(tokens, list):
            raise CountingUnavailable("/tokenize returned no token list")
        return len(tokens)

    def _raw(self, text: str) -> int:
        return self._tokenize(text, False)

    def count_prompt(self, user_text: str, template_kwargs: Dict[str, Any]) -> Tuple[int, bool]:
        body: Dict[str, Any] = {"messages": [{"role": "user", "content": user_text}]}
        if template_kwargs:
            body["chat_template_kwargs"] = template_kwargs
        reply = self._post("/apply-template", body)
        prompt = reply.get("prompt")
        if not isinstance(prompt, str) or user_text not in prompt:
            raise CountingUnavailable("/apply-template returned no usable prompt")
        return self._tokenize(prompt, True), True


class EncodeCounter(Counter):
    """In-process tokenizer with a real encode() (MLX/Hugging Face)."""
    method = "in_process_tokenizer"
    exact = True

    def __init__(self, tokenizer: Any) -> None:
        super().__init__()
        self.tokenizer = tokenizer

    def _raw(self, text: str) -> int:
        self.calls += 1
        return len(self.tokenizer.encode(text))

    def count_prompt(self, user_text: str, template_kwargs: Dict[str, Any]) -> Tuple[int, bool]:
        try:
            templated = self.tokenizer.apply_chat_template(
                [{"role": "user", "content": user_text}], tokenize=False,
                add_generation_prompt=True, **({"enable_thinking": template_kwargs.get("enable_thinking")}
                                               if "enable_thinking" in template_kwargs else {}))
            if isinstance(templated, str) and user_text in templated:
                return len(self.tokenizer.encode(templated)), True
        except Exception:                                    # noqa: BLE001
            pass
        return self.count_text(user_text) + template_allowance(), False


class LocalReplicaCounter(Counter):
    """bpe_tokenizer replica of the served vocabulary; an estimate with margin."""
    method = "local_gguf_vocabulary_replica"
    exact = False

    def __init__(self, tokenizer: Any) -> None:
        super().__init__()
        self.tokenizer = tokenizer

    def _raw(self, text: str) -> int:
        self.calls += 1
        return math.ceil(self.tokenizer.count(text) * (1 + LOCAL_INFLATION))

    def describe(self) -> Dict[str, Any]:
        record = super().describe()
        record.update(vocabulary=getattr(self.tokenizer, "path", None),
                      pre_tokeniser=getattr(self.tokenizer, "pre", None),
                      inflation=LOCAL_INFLATION)
        return record


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------

def _server_props(base_url: str, timeout: float = 3.0) -> Dict[str, Any]:
    try:
        with urllib.request.urlopen(f"{base_url.rstrip('/')}/props", timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:                                        # noqa: BLE001
        return {}


def _local_replica(model: Any, notes: List[str]) -> Optional[Counter]:
    import bpe_tokenizer
    path = os.environ.get("QWEN_LOCAL_TOKENIZER_VOCAB", "").strip()
    if not path:
        base = getattr(model, "base_url", None)
        props = _server_props(base) if base else {}
        path = str(props.get("model_path") or getattr(model, "model_path", "") or "")
    if not path or not path.lower().endswith(".gguf") or not os.path.isfile(path):
        notes.append("local replica unavailable: no readable GGUF vocabulary path")
        return None
    try:
        return LocalReplicaCounter(bpe_tokenizer.load(path))
    except Exception as exc:                                 # noqa: BLE001
        notes.append(f"local replica unavailable: {type(exc).__name__}: {exc}")
        return None


def select_counters(model: Any, tokenizer: Any) -> Tuple[Optional[Counter], Optional[Counter], List[str]]:
    """(piece counter for allocation, prompt counter for final validation, notes).

    With llama-server, the local replica (when available) measures pieces
    quickly and the native endpoint validates the assembled prompt exactly.
    """
    import llm_backend
    preference = counter_preference()
    notes: List[str] = [f"QWEN_TOKEN_COUNTER={preference}"]
    if preference == "none":
        return None, None, notes + ["token counting disabled by configuration"]
    native = None
    if isinstance(model, llm_backend.LlamaServerModel) and preference in ("auto", "native"):
        candidate = NativeCounter(model.base_url)
        try:
            candidate.count_text("token budget probe")
            native = candidate
        except CountingUnavailable as exc:
            notes.append(f"native tokenisation unavailable: {exc}")
    if (tokenizer is not None and not isinstance(tokenizer, llm_backend.GGUFTokenizer)
            and callable(getattr(tokenizer, "encode", None)) and preference == "auto"):
        counter = EncodeCounter(tokenizer)
        return counter, counter, notes
    local = _local_replica(model, notes) if preference in ("auto", "local") else None
    if native is not None:
        return (local or native), native, notes
    if local is not None:
        return local, local, notes
    return None, None, notes + ["no token counter available"]


# ---------------------------------------------------------------------------
# Budget
# ---------------------------------------------------------------------------

def context_window(model: Any = None) -> Tuple[int, str]:
    """The configured window and where it came from."""
    import llm_backend
    handle = model if isinstance(model, llm_backend.LlamaServerModel) else llm_backend._LAST_LOADED_MODEL
    if isinstance(handle, llm_backend.LlamaServerModel):
        try:
            found = handle.context_size()
        except Exception:                                    # noqa: BLE001
            found = None
        if found:
            return int(found), "llama-server /props"
    raw = os.environ.get("LLAMA_SERVER_CTX", "").strip()
    if raw:
        try:
            return int(raw), "LLAMA_SERVER_CTX"
        except ValueError:
            pass
    return DEFAULT_CONTEXT, "default (server metadata unavailable)"


def max_request_tokens(output_tokens: int) -> int:
    """Exactly what generate() will request: output plus the thinking allowance."""
    import llm_backend
    return int(output_tokens) + int(llm_backend.thinking_token_allowance())


def template_kwargs() -> Dict[str, Any]:
    import llm_backend
    enabled = bool(llm_backend.thinking_enabled())
    kwargs: Dict[str, Any] = {"enable_thinking": enabled}
    if enabled:
        effort = llm_backend.reasoning_effort()
        if effort:
            kwargs["reasoning_effort"] = effort
    return kwargs


class Budget:
    """One request's token budget and its audit receipt."""

    def __init__(self, piece: Counter, prompt: Counter, context: int, context_source: str,
                 request_tokens: int, notes: Optional[List[str]] = None,
                 kwargs: Optional[Dict[str, Any]] = None) -> None:
        self.piece = piece
        self.prompt = prompt
        self.context = int(context)
        self.context_source = context_source
        self.request_tokens = int(request_tokens)
        self.safety = safety_tokens()
        self.allowance = template_allowance()
        self.kwargs = kwargs if kwargs is not None else template_kwargs()
        self.notes = list(notes or [])
        self.decisions: List[Dict[str, Any]] = []
        self.validations: List[Dict[str, Any]] = []
        self.template_overhead: Optional[int] = None

    # The total the request may contain, template included.
    @property
    def prompt_cap(self) -> int:
        return self.context - self.request_tokens - self.safety

    def planning_overhead(self) -> int:
        """Template tokens to set aside while allocating pieces."""
        return self.template_overhead if self.template_overhead is not None else self.allowance

    def measure_template(self) -> None:
        """Measure template overhead once, exactly when the prompt counter can."""
        if not self.prompt.template_measured:
            return
        probe = "template overhead probe"
        try:
            total, measured = self.prompt.count_prompt(probe, self.kwargs)
            if measured:
                self.template_overhead = max(0, total - self.prompt.count_text(probe))
        except CountingUnavailable as exc:
            self.notes.append(f"template measurement unavailable: {exc}")

    def count(self, text: str) -> int:
        return self.piece.count_text(text)

    def validate(self, user_text: str) -> Dict[str, Any]:
        """Measure the whole request; the result decides whether it may be sent."""
        try:
            total, measured = self.prompt.count_prompt(user_text, self.kwargs)
            method = self.prompt.method
        except CountingUnavailable as exc:
            # Fall back to the piece counter plus the allowance, recorded.
            total = self.piece.count_text(user_text) + self.allowance
            measured, method = False, self.piece.method + " (prompt validation fallback)"
            self.notes.append(f"final validation fallback: {exc}")
        record = {"prompt_tokens": int(total), "template_measured": bool(measured), "method": method,
                  "exact": bool(measured and self.prompt.exact and method == self.prompt.method),
                  "prompt_cap": self.prompt_cap, "fits": total <= self.prompt_cap,
                  "chars": len(user_text)}
        self.validations.append(record)
        return record

    def decide(self, **decision: Any) -> None:
        self.decisions.append(decision)

    def receipt(self) -> Dict[str, Any]:
        last = self.validations[-1] if self.validations else {}
        return {
            "version": 1, "mode": MODE_TOKENS,
            "context_window": self.context, "context_source": self.context_source,
            "max_request_tokens": self.request_tokens,
            "safety_margin_tokens": self.safety,
            "template_overhead_tokens": self.template_overhead,
            "template_allowance_tokens": None if self.template_overhead is not None else self.allowance,
            "prompt_cap_tokens": self.prompt_cap,
            "rule": "prompt_tokens (template included) + max_request_tokens + safety_margin <= context_window",
            "piece_counter": self.piece.describe(), "prompt_counter": self.prompt.describe(),
            "prompt_tokens": last.get("prompt_tokens"), "prompt_tokens_exact": last.get("exact", False),
            "fits": last.get("fits"),
            "headroom_after_max_request": (self.context - last["prompt_tokens"] - self.request_tokens)
                                          if last else None,
            "validations": self.validations, "decisions": self.decisions, "notes": self.notes,
            "legacy_generation_headroom_removed": ("GENERATION_HEADROOM_TOKENS reserved room for the answer, "
                                                   "which max_request_tokens already contains; replaced by the "
                                                   "explicit template allowance/measurement and safety margin."),
        }


def make_budget(model: Any, tokenizer: Any, output_tokens: int,
                counters: Optional[Tuple[Optional[Counter], Optional[Counter], List[str]]] = None) -> Tuple[Optional[Budget], List[str]]:
    """A Budget, or (None, reasons) when no defensible counter exists."""
    piece, prompt, notes = counters if counters is not None else select_counters(model, tokenizer)
    if piece is None or prompt is None:
        return None, notes
    context, source = context_window(model)
    budget = Budget(piece, prompt, context, source, max_request_tokens(output_tokens), notes)
    budget.measure_template()
    return budget, notes


# The thinking-retry ceiling in llm_backend estimates prompt size from
# characters. A measured count recorded here lets it use the real figure for
# the same messages; nothing else about retries changes.
_MEASURED: Dict[str, int] = {}
_MEASURED_LOCK = threading.Lock()


def _messages_key(contents: List[str]) -> str:
    return hashlib.sha256("\x1e".join(contents).encode("utf-8", "surrogatepass")).hexdigest()


def note_measured_prompt(user_text: str, tokens: int) -> None:
    with _MEASURED_LOCK:
        if len(_MEASURED) > 64:
            _MEASURED.clear()
        _MEASURED[_messages_key([user_text])] = int(tokens)


def measured_prompt_tokens(contents: List[str]) -> Optional[int]:
    with _MEASURED_LOCK:
        return _MEASURED.get(_messages_key(contents))
