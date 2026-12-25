"""Reject sensitive input before masking. Recheck every outbound string field."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable, Mapping
from urllib.parse import unquote

_RULES = {
    "api_key": r"(?<![a-z0-9])(?:sk-[\w-]{6,}|AIza[\w-]{8,}|gh[po]_[\w-]{6,}|xox[baprs]-[\w-]{6,}|AKIA[A-Z0-9]{12,})",
    "jwt": r"eyJ[A-Za-z0-9_-]{4,}(?:\.[A-Za-z0-9_-]+){1,2}",
    "bearer": r"\bbearer\s+[A-Za-z0-9._~+/\-=]{8,}",
    "private_key": r"-----\s*(?:BEGIN|END)\s+(?:[\w-]+\s+)*PRIVATE KEY\s*-----",
    "password": r"""\b(?:password|passwd|api[_-]?key|access[_-]?token|secret)["']?\s*[:=]""",
    "sensitive_file": r"(?:secret\.key|lead\.key|current-mcp-url\.txt)",
    "email": r"""[^\s<>@"']@[^\s<>@"']+\.[a-z]{2,}""",
    "username_path": r"(?:[a-z]:[\\/]+users[\\/]+|/(?:users|home)/)[^\\/\s]+",
    "phone": r"(?<!\w)(?:\+?\d{1,3}[ (.)-]*)?(?:\(\d{2,4}\)|\d{2,4})[ .-]?\d{3,4}[ .-]?\d{4}(?!\w)",
}
_PATTERNS = {reason: re.compile(expr, re.I) for reason, expr in _RULES.items()}
_IPV4 = re.compile(r"(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?!\d)")
_ALLOWED_ADDRESSES = {"127.0.0.1", "0.0.0.0"}


def privacy_reasons(text: str) -> set[str]:
    """Return categories only. Never echo matching data in logs or exceptions."""
    text = unicodedata.normalize("NFKC", unquote(text) if "%" in text else text)
    reasons = {key for key, regex in _PATTERNS.items() if regex.search(text)}
    for address in _IPV4.findall(text):
        if address not in _ALLOWED_ADDRESSES and all(int(n) <= 255 for n in address.split(".")):
            reasons.add("ipv4")
    return reasons


def sanitize(text: str) -> str | None:
    return None if privacy_reasons(text) else text


def _fields(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield str(key)
            yield from _fields(item)
    elif isinstance(value, (tuple, list)):
        for item in value:
            yield from _fields(item)


@dataclass
class SanitizationAudit:
    dropped: int = 0
    reasons: Counter = field(default_factory=Counter)

    def accept(self, text: str) -> bool:
        reasons = privacy_reasons(text)
        if reasons:
            self.dropped += 1
            self.reasons.update(reasons)
            return False
        return True

    def verify(self, splits: Mapping[str, Iterable[dict]]) -> dict:
        survivors = Counter()
        counts = Counter()
        for split, rows in splits.items():
            for row in rows:
                counts[split] += 1
                for value in _fields(row):
                    survivors.update(privacy_reasons(value))
        if survivors:
            raise ValueError(f"privacy audit failed: {dict(survivors)}")
        return {
            "dropped": self.dropped,
            "dropped_by_reason": dict(sorted(self.reasons.items())),
            "audited_rows": dict(counts),
            "surviving_emails": 0,
            "surviving_raw_usernames": 0,
            "surviving_secret_patterns": 0,
            "passed": True,
        }
