"""Compare both teachers on identical masked dev examples, one model at a time."""

from __future__ import annotations

import argparse
import html
from collections import Counter
from pathlib import Path
from statistics import median

from ..quality_gates import gate_errors
from .common import TEACHERS, batches, read_export, run_teacher, save_json, teacher_vocab


def compare(rows: list[dict], batch_size: int, vocab, runner=run_teacher) -> dict:
    samples = [dict(r) for r in rows]
    metrics = {}

    def evaluate(generate):
        times = []
        failures = Counter()
        passed = 0
        for batch in batches(rows, batch_size):
            outputs, seconds = generate(batch)
            times.append(seconds)
            for row, text in zip(batch, outputs, strict=True):
                errors = gate_errors(row["src"], text, vocab)
                failures.update(errors)
                passed += not errors
                by_id[row["id"]][teacher] = {"zh": text, "errors": errors}
        return {
            "gate_pass_rate": passed / len(rows),
            "failures": dict(failures),
            "median_batch_ms": median(times) * 1000,
            "mean_ms_per_item": sum(times) * 1000 / len(rows),
            "sentences_per_second": len(rows) / sum(times),
        }

    by_id = {s["id"]: s for s in samples}
    for teacher in TEACHERS:
        metrics[teacher] = runner(teacher, evaluate)
    return {"models": TEACHERS, "metrics": metrics, "samples": samples}


def markdown(report: dict) -> str:
    def cell(text):
        return html.escape(text).replace("|", "&#124;").replace("\n", "<br>")

    lines = [
        "# Teacher comparison",
        "",
        "| Model | Pass | Median batch ms | Sentences/s |",
        "|---|---:|---:|---:|",
    ]
    for name, stats in report["metrics"].items():
        lines.append(
            f"| {name} | {stats['gate_pass_rate']:.1%} | {stats['median_batch_ms']:.1f} | {stats['sentences_per_second']:.2f} |"
        )
    lines.extend(["", "| Source | Hy-MT3 | Qwen2.5 |", "|---|---|---|"])
    for row in report["samples"]:
        cells = [cell(row["src"])]
        for teacher in TEACHERS:
            result = row[teacher]
            text = cell(result["zh"])
            if result["errors"]:
                text += "<br>⚠ " + ", ".join(result["errors"])
            cells.append(text)
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("artifacts/comparison"))
    parser.add_argument("--vocab", type=Path)
    parser.add_argument("--batch-size", type=int, default=8)
    args = parser.parse_args()
    rows = read_export(args.data, "teacher_compare")
    report = compare(rows, args.batch_size, teacher_vocab(args.vocab))
    args.output.mkdir(parents=True, exist_ok=True)
    save_json(args.output / "comparison.json", report)
    (args.output / "comparison.md").write_text(markdown(report), encoding="utf-8")


if __name__ == "__main__":
    main()
