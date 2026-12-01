"""
bpe_tokenizer.py -- local token counting from a llama.cpp GGUF vocabulary.

A pure-Python byte-level BPE tokenizer that reads the vocabulary, merges and
pre-tokeniser type from a GGUF file's metadata (the served model's own file, or
a vocabulary-only GGUF). It makes no network request and loads no weights: the
metadata block at the start of the file is read and the rest is skipped.

Scope and accuracy
------------------
Only the pre-tokenisers whose regular expressions are reproduced here exactly
(qwen2, qwen35) are supported; any other type is refused rather than guessed.
Python's ``unicodedata`` may differ from llama.cpp's Unicode tables for rare
characters, and special-token parsing follows llama.cpp's ``parse_special``
default only for ``<|...|>`` tokens. The count is therefore treated by
``token_budget`` as an estimate with an explicit margin, never as exact, unless
it has been checked against the server's own tokenizer.
"""
from __future__ import annotations

import functools
import re
import struct
import threading
import unicodedata
from typing import Dict, List, Optional

SUPPORTED_PRE_TOKENISERS = ("qwen2", "qwen35")

_TYPE_SIZES = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
_TYPE_FORMATS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f",
                 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
_WANTED = ("tokenizer.ggml.model", "tokenizer.ggml.pre", "tokenizer.ggml.tokens",
           "tokenizer.ggml.merges")


class TokenizerUnavailable(RuntimeError):
    """The file cannot provide a supported, complete tokenizer."""


def read_gguf_tokenizer_metadata(path: str) -> Dict[str, object]:
    """Stream the GGUF key/value block; skip everything that is not needed."""
    out: Dict[str, object] = {}
    try:
        handle = open(path, "rb")
    except OSError as exc:
        raise TokenizerUnavailable(f"cannot open {path}: {type(exc).__name__}") from exc
    with handle:
        def read(n: int) -> bytes:
            data = handle.read(n)
            if len(data) != n:
                raise TokenizerUnavailable("truncated GGUF metadata")
            return data

        def u32() -> int:
            return struct.unpack("<I", read(4))[0]

        def u64() -> int:
            return struct.unpack("<Q", read(8))[0]

        def string() -> str:
            return read(u64()).decode("utf-8", "replace")

        def value(kind: int, keep: bool):
            if kind == 8:
                return string() if keep else handle.seek(u64(), 1)
            if kind == 9:
                item, count = u32(), u64()
                if item == 8:
                    if keep:
                        return [string() for _ in range(count)]
                    for _ in range(count):
                        handle.seek(u64(), 1)
                    return None
                if item in _TYPE_SIZES:
                    handle.seek(_TYPE_SIZES[item] * count, 1)
                    return None
                return [value(item, keep) for _ in range(count)]
            if kind in _TYPE_SIZES:
                return struct.unpack(_TYPE_FORMATS[kind], read(_TYPE_SIZES[kind]))[0]
            raise TokenizerUnavailable(f"unknown GGUF value type {kind}")

        if read(4) != b"GGUF":
            raise TokenizerUnavailable("not a GGUF file")
        version = u32()
        if version < 2:
            raise TokenizerUnavailable(f"unsupported GGUF version {version}")
        u64()                                   # tensor count
        for _ in range(u64()):
            key = string()
            kind = u32()
            keep = key in _WANTED
            result = value(kind, keep)
            if keep:
                out[key] = result
            if all(k in out for k in _WANTED):
                break
    return out


def _class(categories: str) -> str:
    ranges, start, previous = [], None, None
    for cp in range(0x110000):
        if unicodedata.category(chr(cp))[0] in categories:
            if start is None:
                start = previous = cp
            elif cp == previous + 1:
                previous = cp
            else:
                ranges.append((start, previous))
                start = previous = cp
    if start is not None:
        ranges.append((start, previous))
    esc = lambda c: re.escape(chr(c))
    return "".join(esc(a) if a == b else f"{esc(a)}-{esc(b)}" for a, b in ranges)


@functools.lru_cache(maxsize=1)
def _unicode_classes():
    return _class("L"), _class("M"), _class("N")


def _pattern(pre: str) -> "re.Pattern":
    letters, marks, numbers = _unicode_classes()
    contractions = r"(?:'[sS]|'[tT]|'[rR][eE]|'[vV][eE]|'[mM]|'[lL][lL]|'[dD])"
    if pre == "qwen35":      # llama-vocab.cpp LLAMA_VOCAB_PRE_TYPE_QWEN35
        body = (rf"|[^\r\n{letters}{numbers}]?[{letters}{marks}]+|[{numbers}]"
                rf"| ?[^\s{letters}{marks}{numbers}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+")
    elif pre == "qwen2":     # llama-vocab.cpp LLAMA_VOCAB_PRE_TYPE_QWEN2
        body = (rf"|[^\r\n{letters}{numbers}]?[{letters}]+|[{numbers}]"
                rf"| ?[^\s{letters}{numbers}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+")
    else:
        raise TokenizerUnavailable(f"pre-tokeniser {pre!r} is not supported")
    return re.compile(contractions + body)


def _bytes_to_unicode() -> Dict[int, str]:
    bs = (list(range(ord("!"), ord("~") + 1)) + list(range(ord("¡"), ord("¬") + 1))
          + list(range(ord("®"), ord("ÿ") + 1)))
    cs, extra = bs[:], 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + extra)
            extra += 1
    return dict(zip(bs, map(chr, cs)))


class BPETokenizer:
    """Byte-level BPE with a llama.cpp-compatible pre-tokeniser."""

    def __init__(self, path: str):
        meta = read_gguf_tokenizer_metadata(path)
        missing = [k for k in _WANTED if k not in meta]
        if missing:
            raise TokenizerUnavailable(f"GGUF lacks {', '.join(missing)}")
        if meta["tokenizer.ggml.model"] != "gpt2":
            raise TokenizerUnavailable(f"tokenizer model {meta['tokenizer.ggml.model']!r} is not byte-level BPE")
        self.path = path
        self.pre = str(meta["tokenizer.ggml.pre"])
        self.regex = _pattern(self.pre)
        tokens: List[str] = list(meta["tokenizer.ggml.tokens"])   # type: ignore[arg-type]
        self.vocab = {t: i for i, t in enumerate(tokens)}
        self.ranks = {tuple(m.split(" ", 1)): i for i, m in enumerate(meta["tokenizer.ggml.merges"])}  # type: ignore[union-attr]
        self.byte_map = _bytes_to_unicode()
        missing_bytes = [c for c in self.byte_map.values() if c not in self.vocab]
        if missing_bytes:
            raise TokenizerUnavailable("vocabulary lacks byte-level fallback tokens")
        specials = sorted((t for t in self.vocab if t.startswith("<|") and t.endswith("|>")),
                          key=len, reverse=True)
        self.special = {t: self.vocab[t] for t in specials}
        self.special_re = re.compile("(" + "|".join(map(re.escape, specials)) + ")") if specials else None
        self._cache: Dict[str, tuple] = {}
        self._lock = threading.Lock()

    def _bpe(self, word: str) -> tuple:
        cached = self._cache.get(word)
        if cached is not None:
            return cached
        parts = list(word)
        while len(parts) > 1:
            best = None
            for i in range(len(parts) - 1):
                rank = self.ranks.get((parts[i], parts[i + 1]))
                if rank is not None and (best is None or rank < best[0]):
                    best = (rank, i)
            if best is None:
                break
            i = best[1]
            parts[i:i + 2] = [parts[i] + parts[i + 1]]
        result = tuple(self.vocab[p] for p in parts)
        with self._lock:
            if len(self._cache) < 200_000:
                self._cache[word] = result
        return result

    def encode(self, text: str, parse_special: bool = True) -> List[int]:
        ids: List[int] = []
        chunks = self.special_re.split(text) if (parse_special and self.special_re) else [text]
        for chunk in chunks:
            if not chunk:
                continue
            if parse_special and chunk in self.special:
                ids.append(self.special[chunk])
                continue
            for word in self.regex.findall(chunk):
                ids.extend(self._bpe("".join(self.byte_map[b] for b in word.encode("utf-8"))))
        return ids

    def count(self, text: str) -> int:
        return len(self.encode(text))


_LOADED: Dict[str, BPETokenizer] = {}
_LOAD_LOCK = threading.Lock()


def load(path: str) -> BPETokenizer:
    """One tokenizer per file per process."""
    with _LOAD_LOCK:
        if path not in _LOADED:
            _LOADED[path] = BPETokenizer(path)
        return _LOADED[path]


def self_test(tokenizer: BPETokenizer, inp_path: str, out_path: str) -> Dict[str, int]:
    """Compare with llama.cpp reference vectors (``*.gguf.inp``/``*.gguf.out``)."""
    inputs = open(inp_path, encoding="utf-8").read().split("\n__ggml_vocab_test__\n")
    outputs = open(out_path, encoding="utf-8").read().strip("\n").split("\n")
    matched = 0
    for text, expected in zip(inputs, outputs):
        matched += tokenizer.encode(text, parse_special=False) == [int(x) for x in expected.split()]
    return {"cases": min(len(inputs), len(outputs)), "matched": matched}
