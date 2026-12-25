"""Local CPU evaluation. Only the streaming child process loads the CT2 model."""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from time import perf_counter

from .protect import PLACEHOLDER_RE, Segment, restore, segment, verify_placeholders

_MIB = 1024 * 1024


def memory() -> dict:
    """Windows process lifetime peak, current working set and current private commit."""
    if sys.platform != "win32":
        import psutil
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return {
            "rss_mib": psutil.Process().memory_info().rss / _MIB,
            "peak_working_set_mib": peak / (_MIB if sys.platform == "darwin" else 1024),
            "private_committed_mib": None,
        }
    from ctypes import wintypes

    class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    current = ctypes.WinDLL("kernel32", use_last_error=True).GetCurrentProcess
    current.restype = wintypes.HANDLE
    query = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    query.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX), wintypes.DWORD]
    query.restype = wintypes.BOOL
    info = PROCESS_MEMORY_COUNTERS_EX()
    info.cb = ctypes.sizeof(info)
    if not query(current(), ctypes.byref(info), info.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return {
        "rss_mib": info.WorkingSetSize / _MIB,
        "peak_working_set_mib": info.PeakWorkingSetSize / _MIB,
        "private_committed_mib": info.PrivateUsage / _MIB,
    }


def _clean() -> None:
    if {"torch", "transformers"} & sys.modules.keys():
        raise RuntimeError("CPU benchmark worker imported a training runtime")


def worker(model: Path, threads: int, beam: int) -> None:
    from .inference import Translator

    _clean()
    before = memory()
    start = perf_counter()
    translator = Translator(model, threads)
    load_ms = (perf_counter() - start) * 1000
    _clean()
    print(
        json.dumps(
            {
                "before": before,
                "loaded": memory(),
                "load_ms": load_ms,
                "compute_type": translator.engine.compute_type,
            }
        ),
        flush=True,
    )
    for line in sys.stdin:
        texts = json.loads(line)
        if texts is None:
            break
        results = translator.translate(texts, beam)
        print(json.dumps(results), flush=True)
    _clean()
    print(json.dumps(memory()), flush=True)


class Worker:
    """Send only one block at a time. Keep datasets and scoring libraries in the parent."""

    def __init__(self, model: Path, threads: int, beam: int):
        self.command = [
            sys.executable,
            "-m",
            __package__ + ".eval_local",
            "--worker",
            "--model",
            str(model),
            "--intra-threads",
            str(threads),
            "--beam",
            str(beam),
        ]

    def __enter__(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(
            [str(Path(__file__).resolve().parents[1]), env.get("PYTHONPATH", "")]
        )
        self.process = subprocess.Popen(
            self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="ascii", env=env
        )
        try:
            self.stats = self._receive()
        except BaseException:
            self.process.kill()
            self.process.communicate()
            raise
        return self

    def _receive(self):
        response = self.process.stdout.readline()
        if not response:
            raise RuntimeError("CPU evaluation worker exited without a response")
        return json.loads(response)

    def translate(self, texts):
        self.process.stdin.write(json.dumps(texts) + "\n")
        self.process.stdin.flush()
        return self._receive()

    def __exit__(self, exc_type, exc, traceback):
        try:
            if exc_type:
                self.process.kill()
            else:
                self.stats["final"] = self.translate(None)
        finally:
            self.process.communicate()
        if not exc_type and self.process.returncode:
            raise RuntimeError(f"CPU worker exited with code {self.process.returncode}")


def checked_translation(source: str, prediction: str, mapping: dict | None):
    exact = verify_placeholders(source, prediction)
    fallback = not prediction.strip() or not exact
    selected = source if fallback else prediction
    if mapping is None:
        return selected, exact, fallback
    # Validate against the source and audit the restored spans independently.
    if set(PLACEHOLDER_RE.findall(source)) != set(mapping):
        raise ValueError("local map disagrees with masked source")
    restored = restore(selected, mapping)
    cursor = 0
    end = 0
    for match in PLACEHOLDER_RE.finditer(selected):
        cursor += match.start() - end
        value = mapping[match[0]]
        if not restored.startswith(value, cursor):
            raise AssertionError("corrupted restoration")
        cursor += len(value)
        end = match.end()
    return restored, exact, fallback


def score_block(parts: list[Segment], translate, *, masked_only=False) -> dict:
    start = perf_counter()
    inputs = [p.masked for p in parts]
    predictions = translate(inputs)
    exact = 0
    protected = 0
    protected_exact = 0
    fallbacks = 0
    output = []
    for part, prediction in zip(parts, predictions, strict=True):
        mapping = None if masked_only else part.mapping
        translated, ok, fallback = checked_translation(part.masked, prediction, mapping)
        exact += ok
        if PLACEHOLDER_RE.search(part.masked):
            protected += 1
            protected_exact += ok
        fallbacks += fallback
        output.append(part.prefix + translated + part.separator)
    return {
        "segments": len(parts),
        "exact": exact,
        "protected": protected,
        "protected_exact": protected_exact,
        "fallbacks": fallbacks,
        "output": "".join(output),
        "ms": (perf_counter() - start) * 1000,
    }


def summary(blocks: list[dict]) -> dict:
    if not blocks:
        raise ValueError("evaluation set is empty")
    latencies = sorted(r["ms"] for r in blocks)
    n = sum(r["segments"] for r in blocks)
    protected = sum(r["protected"] for r in blocks)
    return {
        "blocks": len(blocks),
        "segments": n,
        "exact_multiset_rate": sum(r["exact"] for r in blocks) / n,
        "protected_segments": protected,
        "protected_exact_rate": sum(r["protected_exact"] for r in blocks) / protected if protected else None,
        "fallback_rate": sum(r["fallbacks"] for r in blocks) / n,
        "p50_ms": latencies[math.ceil(len(blocks) * 0.50) - 1],
        "p95_ms": latencies[math.ceil(len(blocks) * 0.95) - 1],
    }


def benchmark_inputs(directory: Path) -> list[dict]:
    from .corpus import HOLDOUT_PREFIXES

    def read(name):
        report = json.loads((directory / name).read_text(encoding="utf-8"))
        rows = report["samples"]
        by_conversation = {row["cid"][:8]: row for row in rows}
        if len(rows) != 8 or set(by_conversation) != set(HOLDOUT_PREFIXES):
            raise ValueError("expected one benchmark block per sealed conversation")
        return by_conversation

    opus = read("baseline_report.json")
    bergamot = read("baseline_bergamot_report.json")
    result = []
    for cid in HOLDOUT_PREFIXES:
        if opus[cid]["en"] != bergamot[cid]["en"]:
            raise ValueError("baseline reports use different benchmark text")
        row = {"conversation": cid, "en": opus[cid]["en"]}
        for name, baseline in (("zero_shot_opus", opus), ("firefox_bergamot", bergamot)):
            row[name] = {k: baseline[cid][k] for k in ("prot_zh", "ms_prot", "n_placeholder_broken")}
        result.append(row)
    return result


def read_eval(pilot: Path, dev_file: Path):
    from .colab_jobs.common import read_rows

    dev = read_rows(dev_file)
    expected = {row["id"]: row["src"] for row in read_rows(pilot / "export" / "dev_eval.jsonl")}
    if any(expected.get(r["id"]) != r["src"] or not r["zh"].strip() for r in dev):
        raise ValueError("teacher references do not match dev_eval")
    return {
        "dev_eval": dev,
        "placeholder_stress": read_rows(pilot / "local" / "placeholder_stress.jsonl"),
        "sealed_holdout": read_rows(pilot / "local" / "sealed_holdout.jsonl"),
    }


def evaluate(translate, datasets: dict, benchmark: list[dict]) -> dict:
    from sacrebleu.metrics import CHRF

    result = {}
    for split, rows in datasets.items():
        blocks = []
        conversations = defaultdict(list)
        for row in rows:
            part = Segment(row["src"], row.get("mapping", {}))
            block = score_block([part], translate, masked_only=split == "dev_eval")
            blocks.append(block)
            conversations[row["conversation"]].append(block)
        stats = summary(blocks)
        if split == "dev_eval":
            stats["chrf_pp"] = (
                CHRF(word_order=2)
                .corpus_score([r["output"] for r in blocks], [[r["zh"] for r in rows]])
                .score
            )
        if split == "sealed_holdout":
            stats["conversations"] = {k: summary(v) for k, v in conversations.items()}
        if split == "placeholder_stress":
            # checked_translation raises immediately on the first corrupted span.
            stats["corrupted_restorations"] = 0
        result[split] = stats

    blocks = [score_block(segment(row["en"]), translate) for row in benchmark]
    result["benchmark"] = {
        **summary(blocks),
        "samples": [{**row, "candidate": block} for row, block in zip(benchmark, blocks, strict=True)],
    }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--intra-threads", type=int, default=4)
    parser.add_argument("--pilot", type=Path, default=Path("data/pilot"))
    parser.add_argument("--benchmark-dir", type=Path)
    parser.add_argument("--distilled-dev", type=Path)
    parser.add_argument("--output", type=Path, default=Path("artifacts/local_eval.json"))
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--beam", type=int, choices=[2, 4], default=2, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        return worker(args.model, args.intra_threads, args.beam)
    if not args.benchmark_dir or not args.distilled_dev:
        parser.error("--benchmark-dir and --distilled-dev are required")
    from .colab_jobs.common import save_json

    datasets = read_eval(args.pilot, args.distilled_dev)
    benchmark = benchmark_inputs(args.benchmark_dir)
    report = {"intra_threads": args.intra_threads, "beams": {}}
    for beam in (2, 4):
        with Worker(args.model, args.intra_threads, beam) as cpu:
            results = evaluate(cpu.translate, datasets, benchmark)
        report["beams"][beam] = {**results, "worker": cpu.stats}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    save_json(args.output, report)


if __name__ == "__main__":
    main()
