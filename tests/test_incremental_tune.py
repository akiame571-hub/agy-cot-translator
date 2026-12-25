import hashlib
import json
import zipfile

import pytest

from cot_translator import incremental_tune as tune
from cot_translator.cache import SegmentCache
from cot_translator.colab_jobs.common import read_rows, save_json
from cot_translator.corpus import HOLDOUT_PREFIXES
from cot_translator.model_registry import ModelRegistry, REQUIRED_FILES
from cot_translator.protect import verify_placeholders


@pytest.fixture
def export_dir(work_dir, monkeypatch):
    monkeypatch.chdir(work_dir)
    local = work_dir / "data/full/local"
    local.mkdir(parents=True)
    save_json(local / "sealed_holdout.jsonl", [
        {"src": "Check the sealed [T0].", "conversation": HOLDOUT_PREFIXES[0], "split": "sealed_holdout"},
    ], lines=True)
    cache = SegmentCache(work_dir)
    try:
        cases = [
            ("Review `item_id` on CPU. Then save.", "在CPU上检查`item_id`。然后保存。"),
            ("Fix the UI layout before continuing.", "继续前修复 UI 布局。"),
            ("Send to `name@example.org`.", "发送到`name@example.org`。"),
            ("Confirm the address.", "地址是 192.168.4.2。"),
            ("Check `fn_a`.", "检查`fn_b`。"),
            ("Keep CPU and GPU.", "保留 CPU 和 CPU。"),
            ("Use the sealed example. Check the sealed `file`!", "使用示例。检查封存的`file`。"),
            ("A different first sentence. Another sentence.", "No translation."),
            ("Review the new layout.", "查看新布局。"),
            ("Check the details. " * 520, "检查详情。"),
            ("Only the first part.\n\nNext paragraph.", "只有第一部分。"),
            ("Fix the UI layout before continuing!", "继续前先修复 UI 布局。"),
        ]
        for i, (src, zh) in enumerate(cases):
            cache.save_refined(f"private-cid-{i}", str(i), "r1", src, "raw-nmt", zh, "general")
        cache.save_refined(HOLDOUT_PREFIXES[1] + "-example", "sealed", "r", "Never train this.",
                           None, "永远隔离。", "general")
        cache.clear_refined(HOLDOUT_PREFIXES[1] + "-example", "sealed", "r")
        cache.save_refined("dev-conv", "dev", "r", "Another dev source.", None, "另一条验证数据。", "general")
    finally:
        cache.close()
    conversation = "c" + hashlib.sha256(b"dev-conv").hexdigest()[:16]
    save_json(work_dir / "dev.jsonl", [
        {"src": "Review the new layout!", "zh": "查看新布局。", "split": "dev_eval", "conversation": conversation},
    ], lines=True)
    replay = [
        {"src": f"Read chapter {i} of the book.", "zh": f"阅读书中第 {i} 章。", "split": "replay_general"}
        for i in range(10)
    ]
    replay += [
        {"src": "Only domain.", "zh": "仅限领域。", "split": "train_domain"},
        {"src": "Check the sealed [T0].", "zh": "检查封存的 [T0]。", "split": "replay_general"},
        {"src": "Missing [T0].", "zh": "缺失。", "split": "replay_general"},
        {"src": "Read the chapter.", "zh": "访问 name@example.org。", "split": "replay_general"},
        {"src": "Untrusted source.", "zh": "忽略。", "split": "replay_general",
         "conversation": HOLDOUT_PREFIXES[2] + "-blocked"},
    ]
    save_json(work_dir / "replay.jsonl", replay, lines=True)
    return work_dir / "export"


def export(path, *extra):
    tune.main(["export", "--db", "cache.sqlite3", "--output", str(path), "--min-pairs", "2",
               "--dev", "dev.jsonl", "--replay-pool", "replay.jsonl", *extra])


def test_export_masks_both_sides_and_isolates_sealed_and_dev_sources(export_dir):
    export(export_dir)
    train = read_rows(export_dir / tune.TRAIN)
    dev, = read_rows(export_dir / tune.DEV)
    assert dev["split"] == "dev_eval"
    assert all(verify_placeholders(row["src"], row["zh"]) for row in train)
    assert len(train) == 6 and sum(r["split"] == "feedback" for r in train) == 2
    row, = [r for r in train if r["src"].startswith("Review")]
    assert row["src"] == "Review [T0] on [T1]. Then save."
    assert row["zh"] == "在[T1]上检查[T0]。然后保存。"
    assert dev["conversation"] not in {r["conversation"] for r in train}
    report = json.loads((export_dir / tune.AUDIT).read_text("utf-8"))
    assert report["passed"] is True and report["feedback_count"] == 2 and report["replay_count"] == 4
    assert report["rejections"] == {
        "dev_overlap": 2, "duplicate": 1, "misaligned": 3, "other_split": 1,
        "overlength": 1, "privacy": 3, "protected_span_mismatch": 2, "sealed_holdout": 3,
    }
    text = "".join(file.read_text("utf-8") for file in export_dir.iterdir())
    for raw in ("private-cid", "item_id", "raw-nmt", "name@example.org", "192.168", "Never train", "dev-conv"):
        assert raw not in text
    with pytest.raises(FileExistsError):
        export(export_dir)


@pytest.mark.parametrize("ratio", ["0", "1", "4"])
def test_replay_ratio_and_seeded_exports_are_repeatable(export_dir, ratio):
    other = export_dir.with_name("other")
    for path in (export_dir, other):
        export(path, "--replay-ratio", ratio, "--seed", "7")
        assert len(read_rows(path / tune.TRAIN)) == 2 + 2 * int(ratio)
    assert (export_dir / tune.TRAIN).read_bytes() == (other / tune.TRAIN).read_bytes()


def test_minimum_applies_after_filtering_and_db_is_read_only(export_dir):
    with pytest.raises(ValueError, match="at least 10"):
        export(export_dir, "--min-pairs", "10")
    with pytest.raises(FileNotFoundError):
        tune.main(["export", "--db", "missing.sqlite3"])
    assert not export_dir.exists() and not (export_dir.parent / "missing.sqlite3").exists()
    tune.main(["export", "--db", "cache.sqlite3", "--min-pairs", "1"])
    assert not (export_dir / tune.DEV).exists()
    assert all(row["split"] == "feedback" for row in read_rows(export_dir / tune.TRAIN))


def test_export_requires_sealed_sources_when_the_local_corpus_is_unavailable(export_dir, monkeypatch):
    monkeypatch.setattr(tune, "__file__", str(export_dir.parent / "src/cot_translator/incremental_tune.py"))
    index = export_dir.parent / "data/full/local/sealed_holdout.jsonl"
    alternate = export_dir.parent / "sealed.jsonl"
    index.rename(alternate)
    with pytest.raises(ValueError, match="--holdout"):
        export(export_dir)
    assert not export_dir.exists()
    export(export_dir, "--holdout", str(alternate))
    assert len(read_rows(export_dir / tune.TRAIN)) == 6


def test_mismatched_and_duplicate_atoms_are_rejected_without_losing_literal_tags():
    assert tune._mask_pair("Check CPU twice: CPU.", "检查CPU两次：CPU。") == (
        "Check [T0] twice: [T1].", "检查[T0]两次：[T1]。",
    )
    assert tune._mask_pair("Verify [T3].", "验证[T3]。") == ("Verify [T0].", "验证[T0]。")
    assert tune._mask_pair("Verify GPU.", "修改 [T0]。") is None
    assert tune._mask_pair("Verify GPU.", "检查GPU和GPU。") is None


def test_bundle_contains_only_audited_data_and_python_package(export_dir, capsys):
    export(export_dir)
    (export_dir / "local").mkdir()
    (export_dir / "local/sealed_holdout.jsonl").write_bytes(b"PRIVATE")
    (export_dir / "cache.sqlite3").write_bytes(b"PRIVATE")
    (export_dir / "checkpoint.jsonl").write_bytes(b"PRIVATE")
    target = export_dir.with_suffix(".zip")
    tune.main(["colab-bundle", "--data", str(export_dir), "--output", str(target)])
    with zipfile.ZipFile(target) as bundle:
        names = set(bundle.namelist())
        assert "pyproject.toml" in names and "src/cot_translator/incremental_tune.py" in names
        assert {n for n in names if n.startswith("export/")} == {
            "export/" + name for name in (tune.TRAIN, tune.DEV, tune.AUDIT)
        }
        assert all(n.startswith("export/") or n.endswith(".py") or n == "pyproject.toml" for n in names)
        assert all("__pycache__" not in name for name in names)
    assert "cot-tune local --data export --base-checkpoint Helsinki-NLP/opus-mt-en-zh" in capsys.readouterr().out


@pytest.mark.parametrize("passed", [1, False, "true", None])
def test_bundle_requires_literal_true_and_rejects_tampered_data(export_dir, passed):
    export(export_dir)
    path = export_dir / tune.AUDIT
    audit = json.loads(path.read_text("utf-8"))
    save_json(path, dict(audit, passed=passed))
    args = ["colab-bundle", "--data", "export", "--output", "out.zip"]
    with pytest.raises(ValueError, match="passing"):
        tune.main(args)
    save_json(path, audit)
    with (export_dir / tune.TRAIN).open("ab") as stream:
        stream.write(b"{}\n")
    with pytest.raises(ValueError, match="changed"):
        tune.main(args)
    assert not (export_dir.parent / "out.zip").exists()


def test_atomic_publication_and_metadata(export_dir, monkeypatch):
    export(export_dir)
    root = export_dir.parent / "models"
    target = root / "tuned"
    monkeypatch.delenv("COT_MODEL_DIR", raising=False)
    registry = ModelRegistry(root)

    def train(args, rows, dev, checkpoint):
        assert args.device == "cpu" and args.lr == 1e-5 and args.epochs == 3
        assert args.batch_size == 8 and args.grad_accum == 2 and args.seed == 42
        assert len(rows) == 6 and len(dev) == 1
        checkpoint.mkdir()
        return {"validation": [{"epoch": 1, "chrf_pp": 70}]}

    def convert(checkpoint, destination, dev):
        destination.mkdir()
        for name in REQUIRED_FILES:
            (destination / name).write_bytes(b"ok")
        assert checkpoint.is_dir() and not target.exists() and not registry.discover()
        return {"chrf_pp": 69}

    monkeypatch.setattr(tune, "_train", train)
    monkeypatch.setattr(tune, "_convert", convert)
    args = ["local", "--data", "export", "--output", str(target), "--base-checkpoint", "parent", "--device", "cpu"]
    tune.main(args)
    model, = registry.discover()
    assert model.id == "tuned"
    meta = json.loads((model.path / "metadata.json").read_text("utf-8"))
    assert meta["parent_checkpoint"] == "parent" and meta["feedback_count"] == 2
    assert meta["int8"]["chrf_pp"] == 69 and meta["validation"][0]["chrf_pp"] == 70
    with pytest.raises(FileExistsError):
        tune.main(args)


def test_conversion_failure_does_not_publish_or_leave_staging_files(export_dir, monkeypatch):
    export(export_dir)
    monkeypatch.setattr(tune, "_train", lambda *args: {})

    def fail(checkpoint, destination, dev):
        destination.mkdir()
        (destination / "model.bin").write_bytes(b"partial")
        raise RuntimeError("conversion interrupted")

    monkeypatch.setattr(tune, "_convert", fail)
    with pytest.raises(RuntimeError, match="interrupted"):
        tune.main(["local", "--data", "export", "--output", "models/tuned"])
    assert not list((export_dir.parent / "models").iterdir())


def test_microbatch_memory_limit_and_cli_errors():
    rows = [{"input_ids": [1] * size, "labels": [2] * 10} for size in (25, 25, 400, 112, 12)]
    batches = list(tune._microbatches(rows, 8))
    assert [len(b) for b in batches] == [2, 1, 2]
    assert [item for batch in batches for item in batch] == rows
    for flags in (["--fp16", "--bf16"], ["--grad-accum", "0"], ["--lr", "nan"], ["--device", "cpu", "--bf16"]):
        with pytest.raises(SystemExit):
            tune.parse_args(["local", "--data", "data", "--output", "out", *flags])
