"""Colab I/O, validated vocabulary, and one-at-a-time batched GPU inference."""

from __future__ import annotations

import gc
import json
from pathlib import Path
from time import perf_counter

from ..glossary import TERMS, messages
from ..quality_gates import load_vocab, unreachable
from ..sanitize import SanitizationAudit

TEACHERS = {"hy-mt3": "tencent/Hy-MT3-7B", "qwen2.5": "Qwen/Qwen2.5-7B-Instruct"}
OPUS = "Helsinki-NLP/opus-mt-en-zh"


def read_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    if not rows or len({r["id"] for r in rows}) != len(rows):
        raise ValueError(f"empty file or duplicate ids in {path.name}")
    return rows


def read_export(directory: Path, split: str) -> list[dict]:
    audit = json.loads((directory / "sanitization_audit.json").read_text(encoding="utf-8"))
    rows = read_rows(directory / f"{split}.jsonl")
    if not audit["passed"] or audit["audited_rows"][split] != len(rows):
        raise ValueError("missing or inconsistent privacy audit")
    fields = {"src", "id", "conversation", "domain", "split"}
    if any(set(row) != fields or row["split"] != split for row in rows):
        raise ValueError("unexpected export schema")
    SanitizationAudit().verify({split: rows})
    return rows


def save_json(path: Path, value, *, lines: bool = False) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as f:
        if lines:
            for row in value:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        else:
            json.dump(value, f, indent=2, ensure_ascii=False)
    temporary.replace(path)


def teacher_vocab(path: Path | None) -> frozenset[str]:
    if path is None:
        from huggingface_hub import hf_hub_download

        path = Path(hf_hub_download(OPUS, "vocab.json"))
    vocab = load_vocab(path)
    missing = unreachable("".join(TERMS.values()), vocab)
    if missing:
        raise ValueError(f"glossary characters absent from deployed vocabulary: {sorted(missing)}")
    return vocab


def batches(rows: list, size: int):
    if size < 1:
        raise ValueError("batch size must be positive")
    for start in range(0, len(rows), size):
        yield rows[start : start + size]


def run_teacher(teacher: str, task):
    """Run a callback with one live model. Release all model references on return."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise RuntimeError("select a BF16-capable Colab GPU")
    repo = TEACHERS[teacher]
    trust = teacher == "hy-mt3"
    tokenizer = AutoTokenizer.from_pretrained(repo, trust_remote_code=trust, padding_side="left")
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    model = AutoModelForCausalLM.from_pretrained(
        repo, dtype=torch.bfloat16, device_map={"": 0}, trust_remote_code=trust
    ).eval()

    @torch.inference_mode()
    def generate(rows: list[dict], retry: bool = False):
        torch.cuda.synchronize()
        start = perf_counter()
        prompts = [
            tokenizer.apply_chat_template(
                messages(r["src"], teacher, replay=r["split"] == "replay_general", retry=retry),
                tokenize=False,
                add_generation_prompt=True,
            )
            for r in rows
        ]
        inputs = tokenizer(prompts, padding=True, add_special_tokens=False, return_tensors="pt").to(
            model.device
        )
        output = model.generate(
            **inputs,
            do_sample=False,
            num_beams=1,
            max_new_tokens=512 if retry else 384,
            pad_token_id=tokenizer.pad_token_id,
        )
        decoded = tokenizer.batch_decode(output[:, inputs["input_ids"].shape[1] :], skip_special_tokens=True)
        torch.cuda.synchronize()
        return [s.strip() for s in decoded], perf_counter() - start

    try:
        return task(generate)
    finally:
        del model, tokenizer
        gc.collect()
        torch.cuda.empty_cache()
