"""Deterministic reference filters shared by comparison and distillation."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .protect import PLACEHOLDER_RE, verify_placeholders

_HAN = re.compile(r"[\u3400-\u9fff\U00020000-\U0002FA1F]")
_TRADITIONAL = re.compile(
    r"[動畫驗證邏輯檔記憶體預設碼轉結構臺灣網頁軟數據檢試誤開關應該這個與將為從發現實時後刪縮選擇輸執語譯繪顯變區]"
)
_LOOP = re.compile(r"(.)\1{5,}|(.{2,3}?)\2{3,}|(.{4,40}?)\3{2,}")


def load_vocab(path: Path) -> frozenset[str]:
    """Read the deployed Marian token-to-index table, not a SentencePiece inventory."""
    vocab = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(vocab, dict) or not vocab or not all(isinstance(v, int) for v in vocab.values()):
        raise ValueError("expected a Marian vocab.json token-to-id object")
    decoder = {token_id: piece for piece, token_id in vocab.items()}
    if any(decoder[token_id] != piece for piece, token_id in vocab.items()):
        raise ValueError("Marian vocabulary failed token-to-id round trip")
    return frozenset(vocab)


def unreachable(text: str, vocab: frozenset[str]) -> set[str]:
    """Require a standalone token for each Han character, even inside longer pieces."""
    return set(_HAN.findall(text)) - vocab


def gate_errors(source: str, target: str, vocab: frozenset[str] | None = None) -> list[str]:
    errors = []
    if not verify_placeholders(source, target):
        errors.append("placeholders")
    en = PLACEHOLDER_RE.sub("", source).strip()
    zh = PLACEHOLDER_RE.sub("", target).strip()
    if not _HAN.search(zh):
        errors.append("no_chinese")
    if _TRADITIONAL.search(zh):
        errors.append("traditional")
    if not 0.20 <= len(zh) / max(1, len(en)) <= 1.35:
        errors.append("length")
    compact = re.sub(r"\s+", "", zh)
    if _LOOP.search(compact):
        errors.append("repetition")
    if len(re.findall("[A-Za-z]", zh)) > 0.45 * len(compact):
        errors.append("untranslated")
    if vocab is not None and unreachable(zh, vocab):
        errors.append("unreachable")
    return errors
