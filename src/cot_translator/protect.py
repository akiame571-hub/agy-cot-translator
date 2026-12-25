"""Protect atoms before sentence splitting and verify before restoring translations."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Mapping

PLACEHOLDER_RE = re.compile(r"\[T[0-9]+\]")
_ACRONYMS = """
MCP GPU IME DOM API CLI SQL WASM INT8 UTF-8 BF16 FP16 CPU RAM VRAM JSONL HTTP HTML
CSS URL ADB SSH CUDA PDF YAML JSON XML CSV TSV GUI UI UX SDK IDE LSP CDP LLM NMT
BLEU RSS OOM QPS CU OS VM IP DNS TLS SSL JWT OAuth UTF ASCII REGEX AST DAG FIFO LRU
WAL IPC RGB RGBA UV 3D 2D VRM GLB FBX OBJ PNG SVG JPG MP4 WAV TS JS PY RS CPP
""".split()

# The first matching outer atom wins. Quoted paths can include spaces, unquoted
# paths stop at prose whitespace. Leave sentence punctuation outside the match.
_PATH_ROOT = r"(?:[A-Za-z]:[\\/]|\\\\|(?:~|\.{1,2})?/|\.\.?\\)"
_END = r"""[^\s<>"'`*|,;:!?.)\]}，。！？；：]"""
_PATH = _PATH_ROOT + r"""[^\s<>"'`*|,;:!?，。！？；：]*""" + _END
_PATTERNS = [
    r"(?P<fence>`{3,}|~{3,})[\s\S]*?(?P=fence)",
    r"(?P<inline>`{1,2})[^`\n]+(?P=inline)",
    r"(?<!\\)\$\$[\s\S]*?(?<!\\)\$\$",
    r"(?<![\\$])\$(?:\\.|[^$\\\n])+(?<!\\)\$",
    r"⟦T[0-9]+⟧",
    r"""(?:https?|ftp)://[^\s<>"'`，。！？；：]*""" + _END,
    r"""(?P<quote>["'])""" + _PATH_ROOT + r"""[^\r\n"']+(?P=quote)""",
    r"(?<![\w/])" + _PATH,
    r"(?<![\w-])--[a-zA-Z][\w-]*",
    r"(?<![\w.])[vV]?\d+(?:\.\d+)+(?:[-+][A-Za-z0-9.-]*\w)?(?!\w)",
    r"(?<![\w.])(?:[\w-]+\.)+[a-zA-Z][a-zA-Z0-9]{0,11}(?!\w)",
    r"\b[A-Za-z0-9]*_[A-Za-z0-9_]+\b",
    r"\b[A-Za-z0-9]*[a-z][A-Z][A-Za-z0-9]*\b",
    r"\b(?:" + "|".join(map(re.escape, _ACRONYMS)) + r")\b",
]
_PROTECTED = re.compile("|".join(_PATTERNS))
_BOUNDARY = re.compile(r"""[.!?]+['"”’)\]]*(?=\s|$)|[。！？]+|(?:\r?\n[ \t]*){2,}""")
_ABBREVIATION = re.compile(r"\b(?:Dr|Mr|Mrs|Ms|Prof|vs|etc|e\.g|i\.e)\.$", re.I)
_TOKEN = re.compile(r"\S+")


def mask(text: str) -> tuple[str, dict[str, str]]:
    """Escape literal tags at equal-width offsets, including tags inside code."""
    escaped = PLACEHOLDER_RE.sub(lambda m: "⟦" + m[0][1:-1] + "⟧", text)
    mapping: dict[str, str] = {}

    def replace(match: re.Match[str]) -> str:
        key = f"[T{len(mapping)}]"
        mapping[key] = text[match.start() : match.end()]
        return key

    return _PROTECTED.sub(replace, escaped), mapping


def verify_placeholders(source: str, target: str) -> bool:
    """Permit reordering, but require identical tag counts including duplicates."""
    return Counter(PLACEHOLDER_RE.findall(source)) == Counter(PLACEHOLDER_RE.findall(target))


def restore(text: str, mapping: Mapping[str, str]) -> str:
    """Fail closed on invalid tags. Inserted values are never searched again."""
    if Counter(PLACEHOLDER_RE.findall(text)) != Counter(mapping.keys()):
        raise ValueError("placeholder multiset mismatch")
    return PLACEHOLDER_RE.sub(lambda m: mapping[m[0]], text)


@dataclass(frozen=True)
class Segment:
    masked: str
    mapping: dict[str, str]
    separator: str = ""
    prefix: str = ""

    def restore(self, translated: str | None = None) -> str:
        return restore(self.masked if translated is None else translated, self.mapping)


def _clauses(sentence: str, limit: int):
    tokens = list(_TOKEN.finditer(sentence))
    start = 0
    while len(tokens) - start > limit:
        stop = start + limit
        for i in range(stop - 1, start - 1, -1):
            if tokens[i][0].endswith((",", ";", ":")):
                stop = i + 1
                break
        yield tokens[stop].start()
        start = stop


def segment(text: str, max_tokens: int = 160) -> list[Segment]:
    """Split masked text and renumber tags per sentence. Retain exact whitespace."""
    if max_tokens < 1:
        raise ValueError("max_tokens must be positive")
    masked, mapping = mask(text)
    result: list[Segment] = []

    def emit(piece: str) -> None:
        local: dict[str, str] = {}

        def renumber(match: re.Match[str]) -> str:
            key = f"[T{len(local)}]"
            local[key] = mapping[match[0]]
            return key

        prefix = piece[: len(piece) - len(piece.lstrip())]
        body = piece.strip()
        suffix = piece[len(prefix) + len(body) :]
        if not body and result:
            last = result[-1]
            result[-1] = Segment(last.masked, last.mapping, last.separator + piece, last.prefix)
        elif piece:
            result.append(Segment(PLACEHOLDER_RE.sub(renumber, body), local, suffix, prefix))

    def split_long(piece: str) -> None:
        start = 0
        for end in _clauses(piece, max_tokens):
            emit(piece[start:end])
            start = end
        emit(piece[start:])

    start = 0
    for boundary in _BOUNDARY.finditer(masked):
        if boundary.start() < start:
            continue
        end = boundary.end()
        if boundary[0] == "." and _ABBREVIATION.search(masked, start, end):
            continue
        while end < len(masked) and masked[end].isspace():
            end += 1
        split_long(masked[start:end])
        start = end
    split_long(masked[start:])
    return result
