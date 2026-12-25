import json

import pytest

from cot_translator.colab_jobs.common import read_export, read_rows, save_json
from cot_translator.colab_jobs.compare_teachers import compare, markdown
from cot_translator.colab_jobs.distill_teacher import distill, resume
from cot_translator.colab_jobs.finetune_opus import mix_train, validation_steps


def row(i, split="train_domain"):
    return {"id": str(i), "src": "Check [T0].", "domain": "general", "conversation": "sample", "split": split}


def test_comparison_runs_teachers_sequentially_and_records_failures():
    calls = []

    def run(teacher, callback):
        calls.append(teacher)
        text = "检查[T0]。" if teacher == "hy-mt3" else "检查。"
        return callback(lambda rows: ([text] * len(rows), 0.5))

    report = compare([row(i) for i in range(3)], 2, None, runner=run)
    assert calls == ["hy-mt3", "qwen2.5"]
    assert report["metrics"]["hy-mt3"]["gate_pass_rate"] == 1
    assert report["metrics"]["hy-mt3"]["sentences_per_second"] == 3
    assert report["metrics"]["qwen2.5"]["failures"]["placeholders"] == 3
    assert "检查[T0]" in markdown(report)
    assert "placeholders" in markdown(report)


def test_distill_filters_retries_once_and_resumes_torn_write(work_dir):
    rows = [row(0), row(1, "replay_general"), row(2, "dev_eval"), row(3)]
    calls = []

    def generate(batch, retry=False):
        ids = [r["id"] for r in batch]
        calls.append((ids, retry))
        return ["检查[T0]。" if i in {"0", "2"} or (i == "1" and retry) else "检查。" for i in ids], 0.1

    def runner(teacher, callback):
        callback(generate)

    stats = distill(rows, "hy-mt3", work_dir, 4, None, runner=runner)
    assert calls == [(["0", "1", "2", "3"], False), (["1", "3"], True)]
    assert stats["retried"] == 2
    assert stats["rejected"] == 1
    assert [r["id"] for r in read_rows(work_dir / "distilled_train.jsonl")] == ["0", "1"]
    assert [r["id"] for r in read_rows(work_dir / "distilled_dev.jsonl")] == ["2"]
    checkpoint = work_dir / "checkpoint.jsonl"
    valid = checkpoint.read_bytes()
    checkpoint.write_bytes(valid + b'{"partial"')
    assert distill(rows, "hy-mt3", work_dir, 4, None, runner=None) == stats
    assert checkpoint.read_bytes() == valid
    with pytest.raises(ValueError, match="incompatible"):
        resume(checkpoint, rows, "qwen2.5")
    with pytest.raises(ValueError, match="duplicate"):
        resume(checkpoint, rows + [rows[0]], "hy-mt3")


def test_checkpoint_partial_resume_does_not_retranslate_completed_items(work_dir):
    rows = [row(1), row(2)]
    item = {"teacher": "hy-mt3", "row": rows[0], "zh": "检查[T0]。", "initial_errors": []}
    save_json(work_dir / "checkpoint.jsonl", [item], lines=True)

    def generate(batch):
        assert batch == [rows[1]]
        return ["检查[T0]。"], 0.1

    stats = distill(rows, "hy-mt3", work_dir, 2, None, lambda _, fn: fn(generate))
    assert stats["accepted"] == {"train_domain": 2}


def test_export_loader_reaudits_schema_and_values(work_dir):
    save_json(work_dir / "sanitization_audit.json", {"passed": True, "audited_rows": {"train_domain": 1}})
    path = work_dir / "train_domain.jsonl"
    save_json(path, [row(1)], lines=True)
    assert read_export(work_dir, "train_domain") == [row(1)]
    save_json(path, [{**row(1), "mapping": {}}], lines=True)
    with pytest.raises(ValueError, match="schema"):
        read_export(work_dir, "train_domain")
    save_json(path, [{**row(1), "src": "name@example.org"}], lines=True)
    with pytest.raises(ValueError, match="privacy"):
        read_export(work_dir, "train_domain")
    assert json.loads(path.read_text(encoding="utf-8"))["id"] == "1"


def test_balanced_training_after_filtering_and_quarter_epoch_schedule():
    rows = [row(i) for i in range(9)] + [row(i, "replay_general") for i in range(10, 14)]
    mixed = mix_train(rows, 42)
    assert mixed == mix_train(rows, 42)
    assert len(mixed) == 10
    assert sum(r["split"] == "replay_general" for r in mixed) == 2
    assert validation_steps(313) == {79, 157, 235, 313}
    with pytest.raises(ValueError):
        mix_train(rows[:9], 42)
