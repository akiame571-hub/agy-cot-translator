import json

import pytest

from cot_translator.colab_jobs.common import teacher_vocab
from cot_translator.glossary import TERMS, match_terms, messages
from cot_translator.quality_gates import gate_errors, load_vocab, unreachable


def test_terminology_is_matched_per_sentence_and_disabled_for_replay():
    source = "Check the state of both buffers and the stateless solver."
    assert match_terms(source) == {"state": "状态", "buffers": "缓冲区", "solver": "求解器"}
    assert match_terms("A stateless function listens carefully.") == {}
    assert match_terms("A highway crosses the state.", replay=True) == {}
    assert "隧" not in TERMS["tunneling"]
    assert "state 翻译成 状态" not in messages(source, "hy-mt3", replay=True)[0]["content"]


def test_teacher_specific_prompts_use_only_matched_terms():
    source = "Check tunneling at [T0]."
    hy = messages(source, "hy-mt3")
    assert len(hy) == 1 and hy[0]["role"] == "user"
    prompt = hy[0]["content"]
    assert "参考下面的翻译：\ntunneling 翻译成 穿模" in prompt
    assert "保留等量的分隔符" in prompt and prompt.endswith(source)
    assert "solver" not in prompt
    assert "分隔符" not in messages("Check the solver.", "hy-mt3")[0]["content"]
    qwen = messages(source, "qwen2.5")
    assert "tunneling → 穿模" in qwen[0]["content"]
    assert qwen[1] == {"role": "user", "content": source}
    assert messages(source, "qwen2.5", retry=True) != qwen
    with pytest.raises(ValueError):
        messages(source, "other")


@pytest.mark.parametrize(
    "zh", ["動畫", "驗證", "邏輯", "檔案", "記憶體", "預設", "程式碼", "轉移", "互動", "結構"]
)
def test_traditional_variants_rejected(zh):
    assert "traditional" in gate_errors("Check.", zh)


def test_simplified_variants_do_not_trigger_traditional_gate():
    text = "动画验证逻辑文件内存默认程序代码转移互动结构" + "".join(TERMS.values())
    assert "traditional" not in gate_errors("Check the text.", text)


@pytest.mark.parametrize(
    "source,target,reason",
    [
        ("Test", "", "no_chinese"),
        ("Test.", "test", "no_chinese"),
        ("Check [T0].", "检查[T0][T0]。", "placeholders"),
        ("Check [T0].", "检查[T1]。", "placeholders"),
        ("A very long sentence in English.", "好", "length"),
        ("Go", "这是一个特别长的句子", "length"),
        ("Check this.", "检查检查检查检查。", "repetition"),
        ("Check this.", "这是例子这是例子这是例子", "repetition"),
        ("Check this.", "请check this", "untranslated"),
    ],
)
def test_rejection_reasons(source, target, reason):
    assert reason in gate_errors(source, target)


def test_reordered_placeholder_tags_and_ratio_boundaries():
    assert gate_errors("Check [T0] and [T1].", "检查[T1]和[T0]。") == []
    assert gate_errors("1234567890[T12345]", "[T12345]检查") == []
    assert gate_errors("1234567890[T12345]", "[T12345]查") == ["length"]


def test_actual_vocab_json_format_and_standalone_character_reachability(work_dir):
    path = work_dir / "vocab.json"
    path.write_text(json.dumps({"穿": 1, "隧道": 2, "模": 3, "▁隧": 4}), encoding="utf-8")
    vocab = load_vocab(path)
    assert unreachable("隧穿[T0]", vocab) == {"隧"}
    assert gate_errors("Tunnel", "穿模", vocab) == []
    assert "unreachable" in gate_errors("Tunnel", "隧穿", vocab)
    with pytest.raises(ValueError, match="glossary"):
        teacher_vocab(path)
    chars = sorted(set("".join(TERMS.values())))
    path.write_text(json.dumps({c: i for i, c in enumerate(chars)}), encoding="utf-8")
    assert teacher_vocab(path) == frozenset(chars)
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="Marian"):
        load_vocab(path)
    path.write_text(json.dumps({"穿": 1, "模": 1}), encoding="utf-8")
    with pytest.raises(ValueError, match="round trip"):
        load_vocab(path)
