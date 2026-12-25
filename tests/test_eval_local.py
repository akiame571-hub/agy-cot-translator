import json
import sys
from types import SimpleNamespace

import pytest

from cot_translator import eval_local
from cot_translator.corpus import HOLDOUT_PREFIXES
from cot_translator.eval_local import (
    benchmark_inputs,
    checked_translation,
    evaluate,
    memory,
    score_block,
    summary,
)
from cot_translator.inference import Translator
from cot_translator.protect import segment


def test_native_process_lifetime_memory():
    if sys.platform != "win32":
        pytest.importorskip("psutil")
    counters = memory()
    assert counters["peak_working_set_mib"] >= counters["rss_mib"] > 0
    if sys.platform == "win32":
        assert counters["private_committed_mib"] > 0
    else:
        assert counters["private_committed_mib"] is None


def test_clean_worker_guard(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", object())
    with pytest.raises(RuntimeError, match="training runtime"):
        eval_local._clean()


def test_ct2_constructed_first_with_single_inter_thread(monkeypatch, work_dir):
    order = []

    class Engine:
        def __init__(self, path, **kwargs):
            order.append("ct2")
            assert kwargs == {"device": "cpu", "compute_type": "int8", "inter_threads": 1, "intra_threads": 3}

        def translate_batch(self, encoded, **kwargs):
            assert encoded == [["hello", "</s>"]]
            assert kwargs["beam_size"] == 4
            return [SimpleNamespace(hypotheses=[["你好", "</s>"]])]

    class Processor:
        def __init__(self, model_file):
            order.append("spm")

        def encode(self, text, out_type):
            return text.split()

        def decode(self, pieces):
            return "".join(pieces)

    monkeypatch.setitem(sys.modules, "ctranslate2", SimpleNamespace(Translator=Engine))
    monkeypatch.setitem(sys.modules, "sentencepiece", SimpleNamespace(SentencePieceProcessor=Processor))
    translator = Translator(work_dir, 3)
    assert order == ["ct2", "spm", "spm"]
    assert translator.translate(["hello", "token " * 512], 4) == ["你好", ""]


@pytest.mark.parametrize("prediction", ["", "检查", "[T0][T0]", "[T0][T2]"])
def test_corrupt_translation_falls_back_to_exact_original(prediction):
    result, exact, fallback = checked_translation(
        "Use [T0] [T1].", prediction, {"[T0]": "[T1]", "[T1]": "CPU"}
    )
    assert result == "Use [T1] CPU."
    assert not exact and fallback


def test_reordered_translations_and_whitespace_are_restored():
    parts = segment("Check CPU and GPU.\n\nFirst IME.")
    block = score_block(parts, lambda _: ["检查[T1]和[T0]。", "先看[T0]。"])
    assert block["output"] == "检查GPU和CPU。\n\n先看IME。"
    assert summary([block])["protected_exact_rate"] == 1.0
    with pytest.raises(ValueError, match="map"):
        checked_translation("[T0]", "[T0]", {"[T1]": "CPU"})


def test_aligned_benchmarks_and_per_conversation_scoring(work_dir, monkeypatch):
    rows = [
        {"cid": cid, "en": "Check CPU.", "prot_zh": "检查CPU。", "ms_prot": 10, "n_placeholder_broken": 0}
        for cid in HOLDOUT_PREFIXES
    ]
    for name in ("baseline_report.json", "baseline_bergamot_report.json"):
        (work_dir / name).write_text(json.dumps({"samples": rows}), encoding="utf-8")
    benchmark = benchmark_inputs(work_dir)
    assert len(benchmark) == 8
    rows[0]["en"] = "Wrong paragraph."
    (work_dir / "baseline_report.json").write_text(json.dumps({"samples": rows}), encoding="utf-8")
    with pytest.raises(ValueError, match="different"):
        benchmark_inputs(work_dir)

    class CHRF:
        def __init__(self, word_order):
            assert word_order == 2

        def corpus_score(self, hypotheses, references):
            assert hypotheses == references[0]
            return SimpleNamespace(score=100)

    monkeypatch.setitem(sys.modules, "sacrebleu.metrics", SimpleNamespace(CHRF=CHRF))
    case = {"src": "Check [T0].", "mapping": {"[T0]": "CPU"}, "conversation": "a"}
    sets = {
        "dev_eval": [{**case, "zh": "检查[T0]。"}],
        "sealed_holdout": [case, {**case, "conversation": "b"}],
        "placeholder_stress": [case],
    }
    result = evaluate(lambda texts: ["检查[T0]。"] * len(texts), sets, benchmark)
    assert result["dev_eval"]["chrf_pp"] == 100
    assert set(result["sealed_holdout"]["conversations"]) == {"a", "b"}
    assert result["placeholder_stress"]["corrupted_restorations"] == 0
    assert result["benchmark"]["blocks"] == 8
    assert result["benchmark"]["p95_ms"] >= result["benchmark"]["p50_ms"]
