"""Runtime-only structure preservation and bounded SentencePiece input splitting."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from . import protect

PREPROCESS_VERSION = "rt-v1"
DECODING_POLICY_VERSION = "ct2-128p-v1"

# Match the outermost span first, so a fence or math delimiter inside code
# cannot consume later prose. An open fence owns the entire streaming tail.
_RAW = re.compile(
    r"(?P<fence>\x60{3,}|~{3,})[\s\S]*?(?:(?P=fence)|\Z)"
    r"|(?P<inline>\x60{1,2})[^\x60\n]+(?P=inline)"
    r"|\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\]"
    r"|(?<!\\)\$\$[\s\S]*?(?<!\\)\$\$"
)
_MARKUP = re.compile(r"^[ \t]*(?:(?:#{1,6}|[-*+]|\d+[.)]|>+)[ \t]+)+")
_WORD = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]{2,}(?![A-Za-z0-9_])")
_CODE = re.compile(
    r"^(?:[\w.]+\s*(?:\([^)]*\)|(?:[+\-*/]?=|:=).*)[;:]?"
    r"|(?:def|class|import|from|const|let|var|return|function)\s+.*[;:{)]"
    r"|(?:import|from)\s+[\w.]+(?:\s+import\s+[\w.*]+)?)$"
)


@dataclass(frozen=True)
class RuntimeSegment(protect.Segment):
    skip_inference: bool = False

    def render(self, translated: str | None = None) -> str:
        return self.prefix + self.restore(translated) + self.separator


def _raw(text: str) -> RuntimeSegment:
    masked, mapping = protect.mask(text)
    return RuntimeSegment(masked, mapping, skip_inference=True)


def _prose(text: str):
    for line in text.splitlines(keepends=True):
        marker = _MARKUP.match(line)
        if marker:
            yield _raw(marker[0])
            line = line[marker.end():]
        if not line:
            continue
        if _CODE.fullmatch(line.strip()):
            yield _raw(line)
            continue
        for part in protect.segment(line):
            prose = protect.PLACEHOLDER_RE.sub(" ", part.masked)
            yield RuntimeSegment(part.masked, part.mapping, part.separator, part.prefix,
                                 skip_inference=not _WORD.search(prose))


def segment(text: str) -> list[RuntimeSegment]:
    if not text.strip():
        return [_raw(text)]
    result = []
    start = 0
    for match in _RAW.finditer(text):
        # Single-line inline code belongs in the ordinary Stage 1 map.
        if match["inline"]:
            continue
        result.extend(_prose(text[start:match.start()]))
        result.append(_raw(match[0]))
        start = match.end()
    result.extend(_prose(text[start:]))
    return result


class BudgetPiece(tuple):
    """Unpacks as (masked, mapping, separator). parent_tags maps local tags back."""

    def __new__(cls, masked, mapping, separator, parent_tags, too_long):
        piece = super().__new__(cls, (masked, mapping, separator))
        piece.parent_tags = parent_tags
        piece.too_long = too_long
        return piece


_BOUNDARY = re.compile(r"\[T\d+\]\s*|[,;:!?。，；：！？.]+\s*|\s+|(?=\[T\d+\])")


def split_for_piece_budget(
    masked: str, mapping: dict[str, str], count_pieces: Callable[[str], int],
    max_pieces: int = 128,
) -> list[tuple[str, dict[str, str], str]]:
    """count_pieces includes EOS. Count again after renumbering each candidate."""
    if max_pieces < 1:
        raise ValueError("max_pieces must be positive")
    ends = list(dict.fromkeys(m.end() for m in _BOUNDARY.finditer(masked) if m.end()))
    if not ends or ends[-1] != len(masked):
        ends.append(len(masked))
    start = 0

    def candidate(end):
        text = masked[start:end]
        body = text.rstrip()
        tags = protect.PLACEHOLDER_RE.findall(body)
        parents = {f"[T{i}]": tag for i, tag in enumerate(tags)}
        values = {local: mapping[tag] for local, tag in parents.items()}
        local_tags = iter(parents)
        local = protect.PLACEHOLDER_RE.sub(lambda _: next(local_tags), body)
        return BudgetPiece(local, values, text[len(body):], parents,
                           count_pieces(local) > max_pieces)

    parts = []
    index = 0
    while index < len(ends):
        first = candidate(ends[index])
        best = first
        stop = index
        if not first.too_long:
            # Exponential probing bounds the amount re-encoded even on very long input.
            stride = 1
            while stop + 1 < len(ends):
                probe = min(index + stride, len(ends) - 1)
                trial = candidate(ends[probe])
                if trial.too_long:
                    high = probe
                    while high - stop > 1:
                        mid = (stop + high) // 2
                        trial = candidate(ends[mid])
                        if trial.too_long:
                            high = mid
                        else:
                            best, stop = trial, mid
                    break
                best, stop = trial, probe
                stride *= 2
        parts.append(best)
        start = ends[stop]
        index = stop + 1
    return parts
