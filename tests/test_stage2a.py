"""Tests for Stage 2A full-scale corpus, expanded glossary, replay, synthetic terms, and distill speedup."""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from cot_translator.colab_jobs.distill_teacher import distill
from cot_translator.corpus import (
    HOLDOUT_PREFIXES,
    Candidate,
    assert_isolated,
    full,
    iter_thinking,
    normalized,
)
from cot_translator.glossary import TERMS, match_terms, messages
from cot_translator.protect import PLACEHOLDER_RE, segment
from cot_translator.quality_gates import load_vocab, unreachable
from cot_translator.replay_seed import replay_sentences
from cot_translator.sanitize import SanitizationAudit
from cot_translator.synthetic_terms import SYNTHETIC_DOMAINS, synthetic_term_sentences

PILOT_VOCAB = Path("models/pilot_lr2e5/opus-mt-en-zh-cot-ct2-int8/vocab.json")


def test_expanded_glossary_longest_match_and_marian_reachability():
    matched = match_terms("Run a smoke test on norm equivalence and static colliders with zero-motion stamps.")
    assert matched["smoke test"] == "冒烟测试"
    assert matched["norm equivalence"] == "范数等价性"
    assert matched["static colliders"] == "静态碰撞体"
    assert matched["zero-motion stamps"] == "零位移采样点"
    assert match_terms("Run a smoke test", replay=True) == {}
    prompt = messages("Check smoke test on [T0].", "hy-mt3")[0]["content"]
    assert "smoke test 翻译成 冒烟测试" in prompt
    if PILOT_VOCAB.is_file():
        vocab = load_vocab(PILOT_VOCAB)
        bad = {k: unreachable(v, vocab) for k, v in TERMS.items() if unreachable(v, vocab)}
        assert bad == {}


def test_replay_seed_preserves_stage1_500_and_expands_to_4400():
    s1 = replay_sentences()
    assert len(s1) == 500
    s2 = replay_sentences(4400)
    assert len(s2) == 4400
    assert s2[:500] == s1
    assert len({normalized(s) for s in s2}) == 4400
    audit = SanitizationAudit()
    assert all(audit.accept(s) for s in s2)


def test_synthetic_terms_volume_sanitization_and_mask_share():
    items = synthetic_term_sentences()
    assert len(items) >= 350
    assert len(SYNTHETIC_DOMAINS) == len(items)
    assert len({normalized(s) for s in items}) == len(items)
    audit = SanitizationAudit()
    masked_count = 0
    for text in items:
        assert audit.accept(text)
        parts = segment(text)
        assert len(parts) == 1
        prose = PLACEHOLDER_RE.sub(" ", parts[0].masked)
        assert len([w for w in prose.split() if any(ch.isalpha() for ch in w)]) >= 4
        masked_count += bool(parts[0].mapping)
    share = masked_count / len(items)
    assert 0.20 <= share <= 0.75


def test_iter_thinking_reassembles_split_json_and_utf8_chunks(work_dir):
    chunks = work_dir / "conv1" / ".system_generated" / "logs" / "chunks" / "transcript_full"
    chunks.mkdir(parents=True)
    payload = (
        '\ufeff{"thinking": "Verify norm equivalence — 范数等价性 check."}\n'
        '{"thinking": "Check static collider — 静态碰撞体 behavior."}\n'
    ).encode("utf-8")
    # Split right inside a 3-byte Chinese UTF-8 character and across JSON records.
    split1 = payload.index("范".encode("utf-8")) + 1
    split2 = payload.index(b"static") + 3
    (chunks / "00000000.jsonl").write_bytes(payload[:split1])
    (chunks / "00000001.jsonl").write_bytes(payload[split1:split2])
    (chunks / "00000002.jsonl").write_bytes(payload[split2:])
    got = list(iter_thinking(work_dir))
    assert got == [
        ("conv1", "Verify norm equivalence — 范数等价性 check."),
        ("conv1", "Check static collider — 静态碰撞体 behavior."),
    ]


def test_full_profile_isolation_and_quotas():
    rows: list[Candidate] = []
    domains = ("swe/debug", "math/numerical", "physics/3d", "systems/shell/ime", "ui/docs", "general")
    for prefix in HOLDOUT_PREFIXES:
        cid = f"{prefix}-holdout"
        for i in range(4):
            rows.append(Candidate(cid, f"Holdout sentence {prefix} index {i} checks [T0].", domains[i % 6], {"[T0]": f"h_{i}"}))
    for conv_idx in range(110):
        cid = f"trainconv-{conv_idx:03d}"
        for j in range(190):
            masked = j % 3 == 0
            text = f"Conversation {conv_idx} item {j} validates {'[T0]' if masked else 'behavior'} cleanly."
            mapping = {"[T0]": f"fn_{conv_idx}_{j}"} if masked else {}
            rows.append(Candidate(cid, text, domains[(conv_idx + j) % 6], mapping))
    splits = full(rows, seed=42)
    assert len(splits["replay_general"]) == 4400
    assert len(splits["dev_eval"]) == 500
    assert len(splits["placeholder_stress"]) == 500
    assert len(splits["train_domain"]) == 16_000 + len(synthetic_term_sentences())
    assert_isolated(splits["sealed_holdout"], splits["dev_eval"], splits["train_domain"] + splits["replay_general"])


def test_distill_length_sorted_preserves_order_and_resume(work_dir):
    rows = [
        {"id": "long", "conversation": "c1", "split": "train_domain", "domain": "swe/debug", "src": "Check a much longer sentence about regression testing [T0]."},
        {"id": "short", "conversation": "c1", "split": "train_domain", "domain": "swe/debug", "src": "Run smoke test."},
        {"id": "med", "conversation": "c2", "split": "dev_eval", "domain": "math/numerical", "src": "Check spectral radius for convergence."},
    ]
    seen_batches = []

    def fake_runner(teacher, translate):
        def generate(batch, retry=False):
            seen_batches.append([r["id"] for r in batch])
            return ["检查回归测试中的 [T0] 并验证通过。" if "[T0]" in r["src"] else "中文翻译测试结果。" for r in batch], 0.01

        translate(generate)

    stats = distill(rows, "hy-mt3", work_dir / "out", batch_size=2, vocab=None, runner=fake_runner)
    # Pending sorted by len(src): short, med -> batch 1; long -> batch 2.
    assert seen_batches[0] == ["short", "med"]
    assert seen_batches[1] == ["long"]
    assert stats["accepted"]["train_domain"] == 2
    assert stats["accepted"]["dev_eval"] == 1
    train_lines = [json.loads(l)["id"] for l in (work_dir / "out" / "distilled_train.jsonl").read_text("utf-8").splitlines()]
    # Original input order preserved!
    assert train_lines == ["long", "short"]
