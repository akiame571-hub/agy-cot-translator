"""Run Stage 2A with installed cot-distill and cot-finetune entry points.

    python scripts/run_stage2a_colab.py --bundle colab_stage2a_bundle.zip --step all

Use --distill-bin and --finetune-bin for two virtual environments, or run
--step distill and --step finetune separately in their respective environments.
Rerun distill in the same directory to resume distilled/checkpoint.jsonl.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import uuid
import zipfile
from pathlib import Path

SPLITS = ("train_domain", "replay_general", "dev_eval")
MODEL_DIR = "opus-mt-en-zh-cot-ct2-int8"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--step", choices=("distill", "finetune", "all"), default="all")
    parser.add_argument("--bundle", type=Path, help="Extract only export inputs and vocab.json")
    parser.add_argument("--data", type=Path, default=Path("export"))
    parser.add_argument("--vocab", type=Path, default=Path("vocab.json"))
    parser.add_argument("--distilled", type=Path, default=Path("distilled"))
    parser.add_argument("--output", type=Path, default=Path("models/v1_full"))
    parser.add_argument("--batch-size", type=int, default=8, help="Teacher batch size")
    parser.add_argument("--distill-bin", default="cot-distill")
    parser.add_argument("--finetune-bin", default="cot-finetune")
    args = parser.parse_args(argv)
    if args.batch_size < 1:
        parser.error("--batch-size must be positive")
    return args


def check_gpu():
    try:
        probe = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, check=True)
        if "GPU " in probe.stdout:
            print(probe.stdout.strip(), flush=True)
            return
    except (OSError, subprocess.CalledProcessError):
        pass
    try:
        import torch

        if torch.cuda.is_available():
            return
    except ImportError:
        pass
    raise RuntimeError("Select a CUDA GPU runtime before starting Stage 2A")


def extract_inputs(args):
    # Never unpack arbitrary source code, local transcripts or paths from a ZIP.
    names = ["sanitization_audit.json", *(split + ".jsonl" for split in SPLITS)]
    targets = {"export/" + name: args.data / name for name in names}
    targets["vocab.json"] = args.vocab
    with zipfile.ZipFile(args.bundle) as archive:
        entries = archive.namelist()
        for name in targets:
            if entries.count(name) != 1:
                raise ValueError(f"Expected exactly one {name} in the Stage 2A bundle")
        for name, target in targets.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_name(f".{target.name}-{uuid.uuid4().hex}.tmp")
            try:
                with archive.open(name) as src, temp.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                if target.exists():
                    if target.read_bytes() != temp.read_bytes():
                        raise ValueError(f"Existing {name} differs from bundle. Use a fresh workspace.")
                else:
                    temp.rename(target)
            finally:
                temp.unlink(missing_ok=True)


def check_inputs(args):
    audit = json.loads((args.data / "sanitization_audit.json").read_text(encoding="utf-8"))
    if audit.get("passed") is not True:
        raise ValueError("Stage 2A requires a passing sanitization audit")
    for split in SPLITS:
        with (args.data / (split + ".jsonl")).open(encoding="utf-8") as stream:
            count = sum(bool(line.strip()) for line in stream)
        if not count or count != audit["audited_rows"].get(split):
            raise ValueError(f"Empty or unaudited split: {split}")
    vocab = json.loads(args.vocab.read_text(encoding="utf-8"))
    if not isinstance(vocab, dict) or not vocab or any(type(i) is not int for i in vocab.values()):
        raise ValueError("Expected a Marian token-to-id vocab.json")


def main(argv=None):
    args = parse_args(argv)
    check_gpu()
    if args.step in ("distill", "all"):
        if args.bundle:
            extract_inputs(args)
        check_inputs(args)
        subprocess.run([
            args.distill_bin, "--teacher", "hy-mt3", "--data", str(args.data),
            "--output", str(args.distilled), "--vocab", str(args.vocab),
            "--batch-size", str(args.batch_size),
        ], check=True)
    if args.step in ("finetune", "all"):
        for name in ("distilled_train.jsonl", "distilled_dev.jsonl"):
            if not (args.distilled / name).stat().st_size:
                raise ValueError(f"Empty {name}. Complete the distillation step first.")
        if args.output.exists():
            model = args.output / MODEL_DIR
            if all((model / name).is_file() and (model / name).stat().st_size
                   for name in ("model.bin", "metadata.json", "source.spm", "target.spm",
                                "vocab.json", "config.json", "shared_vocabulary.json")):
                print(f"Training complete: {model}")
                return
            raise FileExistsError("Training output is incomplete. Choose a fresh --output to restart training.")
        subprocess.run([
            args.finetune_bin, "--data", str(args.distilled), "--output", str(args.output),
            "--lr", "2e-5", "--batch-size", "32", "--eval-batch-size", "64", "--epochs", "5",
        ], check=True)


if __name__ == "__main__":
    main()
