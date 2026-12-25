import json
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import run_stage2a_colab as runner


def test_runner_cli_defaults_and_invalid_options():
    args = runner.parse_args([])
    assert (args.step, args.batch_size) == ("all", 8)
    assert (args.data, args.vocab, args.distilled, args.output) == (
        Path("export"), Path("vocab.json"), Path("distilled"), Path("models/v1_full"),
    )
    for flags in (["--step", "train"], ["--batch-size", "0"]):
        with pytest.raises(SystemExit):
            runner.parse_args(flags)


@pytest.fixture
def workspace(work_dir, monkeypatch):
    monkeypatch.chdir(work_dir)
    monkeypatch.setattr(runner, "check_gpu", lambda: None)
    with zipfile.ZipFile("stage2a.zip", "w") as archive:
        archive.writestr("export/sanitization_audit.json", json.dumps({
            "passed": True, "audited_rows": {name: 1 for name in runner.SPLITS},
        }))
        for name in runner.SPLITS:
            archive.writestr(f"export/{name}.jsonl", '{"src": "A sample."}\n')
        archive.writestr("vocab.json", '{"token": 1}')
        archive.writestr("export/../unwanted.txt", "unwanted")
        archive.writestr("local/sealed_holdout.jsonl", "private")
    return work_dir


def test_runner_all_extracts_only_inputs_and_resumes_checkpoint(workspace, monkeypatch):
    calls = []
    checkpoint = Path("distilled/checkpoint.jsonl")
    checkpoint.parent.mkdir()
    checkpoint.write_bytes(b"already committed\n")

    def run(cmd, *, check):
        assert check is True
        calls.append(cmd)
        if cmd[0] == "teacher-env":
            assert checkpoint.read_bytes() == b"already committed\n"
            for name in ("distilled_train.jsonl", "distilled_dev.jsonl"):
                (checkpoint.parent / name).write_bytes(b"{}\n")

    monkeypatch.setattr(subprocess, "run", run)
    args = ["--bundle", "stage2a.zip", "--distill-bin", "teacher-env",
            "--finetune-bin", "train-env", "--batch-size", "16"]
    runner.main(args)
    assert calls == [
        ["teacher-env", "--teacher", "hy-mt3", "--data", "export", "--output", "distilled",
         "--vocab", "vocab.json", "--batch-size", "16"],
        ["train-env", "--data", "distilled", "--output", str(Path("models/v1_full")),
         "--lr", "2e-5", "--batch-size", "32", "--eval-batch-size", "64", "--epochs", "5"],
    ]
    assert not Path("unwanted.txt").exists() and not Path("local").exists()
    runner.main(args + ["--step", "distill"])
    assert calls[2:] == calls[:1]
    Path("vocab.json").write_bytes(b"changed")
    with pytest.raises(ValueError, match="differs"):
        runner.main(args)


def test_runner_rejects_failed_audit_and_stops_on_distill_failure(workspace, monkeypatch):
    args = ["--bundle", "stage2a.zip"]
    calls = []

    def fail(cmd, **kwargs):
        calls.append(cmd[0])
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError):
        runner.main(args)
    Path("export/sanitization_audit.json").write_text('{"passed": false}', encoding="utf-8")
    with pytest.raises(ValueError, match="passing"):
        runner.main([])
    assert calls == ["cot-distill"]


def test_runner_finetune_only_uses_existing_distillation(workspace, monkeypatch):
    Path("distilled").mkdir()
    for name in ("distilled_train.jsonl", "distilled_dev.jsonl"):
        (Path("distilled") / name).write_bytes(b"{}\n")
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kwargs: calls.append(cmd[0]))
    runner.main(["--step", "finetune"])
    assert calls == ["cot-finetune"] and not Path("export").exists()


def test_runner_fallback_gpu_probe(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=""))
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False)))
    with pytest.raises(RuntimeError, match="GPU"):
        runner.check_gpu()
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True)))
    runner.check_gpu()
