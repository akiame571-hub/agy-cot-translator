import hashlib
import os
import sqlite3
from pathlib import Path

import pytest

from cot_translator import protect, runtime_text
from cot_translator.cache import RevisionConflict, SegmentCache, SettingsStore, cache_key
from cot_translator.corpus import HOLDOUT_PREFIXES
from cot_translator.model_registry import REQUIRED_FILES, ModelRegistry, fingerprint


@pytest.mark.parametrize("text", [
    "", " \t\r\n ", "中文和标点。", "$x$ + 1", "print('hello')", "CPU GPU",
    "~~~python\nnever translate this tail\n", "\x60\x60\x60js\nsome unfinished code",
])
def test_bypass(text):
    parts = runtime_text.segment(text)
    assert parts and all(part.skip_inference for part in parts)
    assert "".join(part.render() for part in parts) == text


def test_markdown_math_code_and_literal_tags():
    text = (
        "# Look here\r\n- First CPU item\n* Second item\n1. Third item\n> Run "
        "\x60a[T0]\x60 now\n  " + r"Check \(f(x) = [T0]\) and \[y=3\] in C:\a\b.cpp." +
        "\n$$\nA + B\n$$\n~~~js\nvar a = 2;\n~~~\nFinish.\n\x60\x60\x60py\nhold this code"
    )
    parts = runtime_text.segment(text)
    assert "".join(p.render() for p in parts) == text
    inputs = [p.masked for p in parts if not p.skip_inference]
    assert all("\n" not in line for line in inputs)
    assert any("First" in line for line in inputs)
    assert any("Second" in line for line in inputs)
    for raw in ("f(x)", "y=3", "A + B", "hold this", "var a", "b.cpp"):
        assert raw not in " ".join(inputs)
    assert parts[-1].skip_inference


def test_local_tags_budget_and_exact_separators():
    text = "Check CPU,  GPU and\n\tAPI. Validate [T12] at /tmp/hello.py; CPU!"
    masked, mapping = protect.mask(text)
    pieces = runtime_text.split_for_piece_budget(masked, mapping, lambda t: len(t) + 1, 13)
    assert len(pieces) > 3
    restored = []
    for piece in pieces:
        local, tags, sep = piece
        assert not piece.too_long and len(local) + 1 <= 13
        assert list(tags) == [f"[T{i}]" for i in range(len(tags))]
        restored.append(protect.restore(local, tags) + sep)
    assert "".join(restored) == text
    extra = runtime_text.split_for_piece_budget("X" * 200 + " [T10]", {"[T10]": "CPU"}, len, 10)
    assert extra[0].too_long and extra[1][0] == "[T0]"


def test_wal_cache_reuses_masked_results_and_evicts(work_dir):
    cache = SegmentCache(work_dir, max_rows=2)
    try:
        assert cache.db.execute("pragma journal_mode").fetchone()[0] == "wal"
        assert cache.db.execute("pragma cache_size").fetchone()[0] == -512
        cpu, gpu = (runtime_text.segment(f"Check {atom}.")[0] for atom in ("CPU", "GPU"))
        key = cache_key(cpu.masked, "fp", 2)
        assert cache.get(key) is None
        result = {"masked_zh": "检查 [T0]。", "beam_used": 4}
        cache.put(key, result, provisional=True)
        for invalid in ({"fallbacks": 1}, {"truncated": True}, {"error": "exit"}, {"status": "error"}):
            cache.put(key, dict(result, **invalid))
        assert not cache.stats()["cacheRows"]
        cache.put(key, result)
        cached = cache.get(cache_key(gpu.masked, "fp", 2))
        assert gpu.render(cached["masked_zh"]) == "检查 GPU。"
        assert cache.get(cache_key(cpu.masked, "other", 2)) is None
        assert cache.get(cache_key(cpu.masked, "fp", 4)) is None
        assert cache.stats() == {"cacheHits": 1, "cacheMisses": 3, "cacheRows": 1, "feedbackCount": 0}
        k2, k3 = (cache_key(t, "fp", 2) for t in ("Other", "Next"))
        cache.put(k2, result)
        cache.get(key)
        cache.put(k3, result)
        assert cache.stats()["cacheRows"] == 2 and cache.get(k2) is None
        assert not cache.db.in_transaction
    finally:
        cache.close()


def test_settings_atomic_retry_and_revision(work_dir, monkeypatch):
    store = SettingsStore(work_dir)
    assert store.read()["revision"] == 0
    replace = os.replace
    attempts = []

    def busy_once(src, dst):
        attempts.append(src)
        assert Path(src).parent == work_dir
        if len(attempts) == 1:
            raise PermissionError()
        replace(src, dst)

    monkeypatch.setattr(os, "replace", busy_once)
    saved = store.update({"idleTimeoutSec": 9, "autoTranslate": False}, 0)
    assert saved["idleTimeoutSec"] == 30 and saved["revision"] == 1
    with pytest.raises(RevisionConflict):
        SettingsStore(work_dir).update({"displayMode": "zh"}, 0)
    for bad in ({"beamMode": 3}, {"showCodeRaw": 1}, {"displayMode": "other"}, {"x": True}):
        with pytest.raises(ValueError):
            store.update(bad)
    assert store.read() == saved
    assert not list(work_dir.glob(".settings-*"))
    assert store.update({"idleTimeoutSec": 1000})["idleTimeoutSec"] == 300


def test_refinements_are_revision_scoped_and_feedback_survives_force_and_reopen(work_dir):
    cache = SegmentCache(work_dir)
    cid = "private-conversation"
    try:
        saved = cache.save_refined(cid, "b", "r", "Example", "初译", "精翻", "general")
        assert saved == cache.get_refined(cid, "b", "r")
        assert saved["zh"] == "精翻" and saved["sourceTag"] == "ai-refine"
        assert cache.get_refined("other", "b", "r") is None
        assert cache.get_refined(cid, "b", "later") is None
        initial, = cache.list_feedback()
        assert initial["cid_hash"] == hashlib.sha256(cid.encode()).hexdigest()
        assert cid not in str(initial) and "cid" not in initial
        cache.save_refined(cid, "b", "r", "Example", None, "校正", "general", source_tag="manual-edit")
        updated, = cache.list_feedback(limit=1)
        assert updated["created_at"] == initial["created_at"]
        assert updated["updated_at"] >= initial["updated_at"] and updated["nmt_zh"] == "初译"
        assert updated["refined_zh"] == "校正" and updated["source_tag"] == "manual-edit"
        cache.save_refined(cid, "b", "r2", "New example", None, "新版", "general", save_for_finetune=False)
        assert cache.feedback_count() == cache.stats()["feedbackCount"] == 1
        assert cache.list_feedback(0) == []
        cache.clear_refined(cid, "b", "r")
        assert not cache.db.in_transaction
    finally:
        cache.close()
    cache = SegmentCache(work_dir)
    try:
        assert cache.get_refined(cid, "b", "r") is None
        assert cache.get_refined(cid, "b", "r2")["zh"] == "新版"
        assert cache.list_feedback() == [updated]
    finally:
        cache.close()


def test_holdout_is_display_only_and_failed_feedback_rolls_back_override(work_dir):
    cache = SegmentCache(work_dir)
    try:
        for prefix in HOLDOUT_PREFIXES:
            cid = prefix + "-example"
            cache.save_refined(cid, "b", "r", "Example", None, "精翻", "general")
            assert cache.get_refined(cid, "b", "r")["zh"] == "精翻"
        assert cache.feedback_count() == 0
        cache.db.execute("""CREATE TRIGGER fail_feedback BEFORE INSERT ON feedback_pairs
                            BEGIN SELECT RAISE(ABORT, 'fixture'); END""")
        with pytest.raises(sqlite3.IntegrityError):
            cache.save_refined("c", "b", "r", "Example", None, "精翻", "general")
        assert cache.get_refined("c", "b", "r") is None and not cache.db.in_transaction
    finally:
        cache.close()


def make_model(root, name):
    path = root / name / "opus-mt-en-zh-cot-ct2-int8"
    path.mkdir(parents=True)
    for item in REQUIRED_FILES:
        (path / item).write_bytes(item.encode())
    return path


def test_registry_priority_and_fingerprint(work_dir, monkeypatch):
    monkeypatch.delenv("COT_MODEL_DIR", raising=False)
    root = work_dir / "models"
    registry = ModelRegistry(root)
    assert registry.select().status == "error"
    pilot = make_model(root, "pilot_lr2e5")
    make_model(root, "pilot_lr1e5")
    assert registry.select().model.path == pilot
    assert registry.select().status == "fallback"
    full = make_model(root, "v1_full")
    assert registry.select().model.id == "v1_full"
    assert registry.select("pilot_lr1e5").model.id == "pilot_lr1e5"
    external = make_model(work_dir, "external")
    monkeypatch.setenv("COT_MODEL_DIR", str(external))
    assert registry.select("pilot_lr1e5").model.path == external
    (external / "config.json").unlink()
    missing = registry.select()
    assert missing.status == "error" and missing.fallback.path == full
    monkeypatch.delenv("COT_MODEL_DIR")
    fp = fingerprint(full)
    assert fp == fingerprint(full)
    (full / "target.spm").write_bytes(b"different")
    assert cache_key("X", fingerprint(full), 2) != cache_key("X", fp, 2)
    (full / "vocab.json").unlink()
    assert registry.select().model.id == "pilot_lr2e5"
    missing = registry.select("v1_full")
    assert missing.model is None and missing.fallback.path == pilot


def test_settings_compare_and_swap_across_hosts(work_dir):
    import subprocess
    import sys

    script = """
from pathlib import Path
from cot_translator.cache import SettingsStore, RevisionConflict
import sys
settings = SettingsStore(Path(sys.argv[1]))
print("ready", flush=True)
sys.stdin.readline()
try:
    settings.update({"autoTranslate": False}, 0)
except RevisionConflict:
    print("conflict")
else:
    print("saved")
"""
    hosts = [subprocess.Popen([sys.executable, "-B", "-c", script, str(work_dir)],
                              env=dict(os.environ, PYTHONPATH=str(Path("src").resolve())),
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) for _ in range(2)]
    try:
        for host in hosts:
            assert host.stdout.readline().strip() == b"ready"
        for host in hosts:
            host.stdin.write(b"\n")
            host.stdin.flush()
        results = [host.communicate(timeout=5)[0].strip() for host in hosts]
        assert sorted(results) == [b"conflict", b"saved"]
        assert SettingsStore(work_dir).read()["revision"] == 1
    finally:
        for host in hosts:
            host.kill()
            host.wait()
