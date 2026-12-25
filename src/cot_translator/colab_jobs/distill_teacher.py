"""Distill one teacher with resumable batches, a single retry and strict filters."""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from pathlib import Path
from time import perf_counter

from ..quality_gates import gate_errors
from .common import TEACHERS, batches, read_export, run_teacher, save_json, teacher_vocab

SPLITS = ("train_domain", "replay_general", "dev_eval")


def resume(path: Path, rows: list[dict], teacher: str) -> dict:
    """A newline commits one item. Discard only an interrupted final write."""
    expected = {r["id"]: r for r in rows}
    if len(expected) != len(rows):
        raise ValueError("duplicate or overlapping input ids")
    done = {}
    with path.open("a+b") as f:
        f.seek(0)
        while True:
            position = f.tell()
            line = f.readline()
            if not line:
                break
            if not line.endswith(b"\n"):
                f.truncate(position)
                break
            item = json.loads(line)
            key = item["row"]["id"]
            if key in done or expected.get(key) != item["row"] or item["teacher"] != teacher:
                raise ValueError("incompatible checkpoint, choose a fresh output directory")
            done[key] = item
    return done


def distill(rows: list[dict], teacher: str, output: Path, batch_size: int, vocab, runner=run_teacher):
    output.mkdir(parents=True, exist_ok=True)
    path = output / "checkpoint.jsonl"
    done = resume(path, rows, teacher)
    pending = sorted((r for r in rows if r["id"] not in done), key=lambda r: len(r["src"]))

    def translate(generate):
        started = perf_counter()
        resumed = last_report = len(done)
        retried = sum(bool(item["initial_errors"]) for item in done.values())
        with path.open("a", encoding="utf-8", newline="\n") as f:
            for index, batch in enumerate(batches(pending, batch_size), 1):
                outputs, _ = generate(batch)
                first = [gate_errors(r["src"], zh, vocab) for r, zh in zip(batch, outputs, strict=True)]
                failed = [i for i, errors in enumerate(first) if errors]
                retried += len(failed)
                if failed:
                    retries, _ = generate([batch[i] for i in failed], retry=True)
                    for i, replacement in zip(failed, retries, strict=True):
                        outputs[i] = replacement
                for row, text, initial in zip(batch, outputs, first, strict=True):
                    item = {"row": row, "teacher": teacher, "zh": text, "initial_errors": initial}
                    done[row["id"]] = item
                    f.write(json.dumps(item, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
                count = len(done)
                if index % 5 == 0 or count - last_report >= 500 or count == len(rows):
                    elapsed = max(perf_counter() - started, 1e-6)
                    rate = (count - resumed) / elapsed
                    eta = (len(rows) - count) / rate
                    print(
                        f"{teacher} {count}/{len(rows)}  elapsed {elapsed:.1f}s  "
                        f"{rate:.2f} sent/s  ETA {eta:.0f}s  retry {retried / count:.1%}",
                        flush=True,
                    )
                    last_report = count

    if pending:
        runner(teacher, translate)
    accepted = {"train": [], "dev": []}
    counts = Counter()
    errors = Counter()
    retries = 0
    for row in rows:
        item = done[row["id"]]
        retries += bool(item["initial_errors"])
        reasons = gate_errors(row["src"], item["zh"], vocab)
        if reasons:
            errors.update(reasons)
            continue
        split = row["split"]
        counts[split] += 1
        accepted["dev" if split == "dev_eval" else "train"].append({**row, "zh": item["zh"]})
    for name, results in accepted.items():
        save_json(output / f"distilled_{name}.jsonl", results, lines=True)
    stats = {
        "teacher": teacher,
        "total": len(rows),
        "retried": retries,
        "accepted": dict(counts),
        "rejected": len(rows) - sum(counts.values()),
        "rejection_reasons": dict(errors),
    }
    save_json(output / "distill_stats.json", stats)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--teacher", required=True, choices=TEACHERS)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=Path("artifacts/distilled"))
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--vocab", type=Path)
    args = parser.parse_args()
    rows = [row for split in SPLITS for row in read_export(args.data, split)]
    print(distill(rows, args.teacher, args.output, args.batch_size, teacher_vocab(args.vocab)))


if __name__ == "__main__":
    main()
