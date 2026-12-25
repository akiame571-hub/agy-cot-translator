"""Full Marian fine-tuning, quarter-epoch validation and verified CT2 INT8 export."""

from __future__ import annotations

import argparse
import math
import random
from pathlib import Path
from time import perf_counter

from ..inference import Translator
from ..protect import verify_placeholders
from .common import OPUS, batches, read_rows, save_json


def mix_train(rows: list[dict], seed: int) -> list[dict]:
    """Keep the largest exact 4:1 subset after teacher filtering."""
    domain = [r for r in rows if r["split"] == "train_domain"]
    replay = [r for r in rows if r["split"] == "replay_general"]
    units = min(len(domain) // 4, len(replay))
    if not units:
        raise ValueError("need at least four domain and one replay example")
    rng = random.Random(seed)
    mixed = rng.sample(domain, 4 * units) + rng.sample(replay, units)
    rng.shuffle(mixed)
    return mixed


def validation_steps(steps: int) -> set[int]:
    return {math.ceil(quarter * steps / 4) for quarter in range(1, 5)}


def metrics(dev: list[dict], predictions: list[str]) -> dict:
    from sacrebleu.metrics import CHRF

    exact = sum(verify_placeholders(r["src"], p) for r, p in zip(dev, predictions, strict=True))
    score = CHRF(word_order=2).corpus_score(predictions, [[r["zh"] for r in dev]]).score
    return {"chrf_pp": score, "placeholder_exact": exact / len(dev)}


def evaluate_fp(model, tokenizer, dev, batch_size, max_length=512):
    import torch

    model.eval()
    predictions = []
    with torch.inference_mode():
        for batch in batches(dev, batch_size):
            inputs = tokenizer([r["src"] for r in batch], return_tensors="pt", padding=True).to(model.device)
            generated = model.generate(**inputs, num_beams=4, max_length=max_length)
            predictions.extend(tokenizer.batch_decode(generated, skip_special_tokens=True))
    return metrics(dev, predictions)


def train(args):
    import torch
    from transformers import MarianMTModel, MarianTokenizer, get_linear_schedule_with_warmup, set_seed

    set_seed(args.seed)
    if not torch.cuda.is_available():
        raise RuntimeError("select a Colab GPU for training")
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.backends.cudnn.allow_tf32 = True
    tokenizer = MarianTokenizer.from_pretrained(OPUS)
    model = MarianMTModel.from_pretrained(OPUS).cuda()
    rows = read_rows(args.data / "distilled_train.jsonl")
    dev = read_rows(args.data / "distilled_dev.jsonl")
    if any(r["split"] != "dev_eval" for r in dev):
        raise ValueError("validation requires distilled dev_eval rows")
    if {r["conversation"] for r in rows} & {r["conversation"] for r in dev}:
        raise ValueError("training and validation conversations overlap")

    # Never truncate a placeholder or its translation to fit Marian positions.
    def fits(row):
        pair = tokenizer(row["src"], text_target=row["zh"])
        return max(len(pair["input_ids"]), len(pair["labels"])) <= model.config.max_position_embeddings

    train_rows = mix_train([r for r in rows if fits(r)], args.seed)
    if not all(fits(r) for r in dev):
        raise ValueError("overlength validation pair, resegment before training")
    steps = math.ceil(len(train_rows) / args.batch_size)
    validate_at = validation_steps(steps)
    total = steps * args.epochs
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)
    scheduler = get_linear_schedule_with_warmup(optimizer, math.ceil(0.06 * total), total)
    best = (-1.0, -1.0)
    stale = 0
    history = []
    checkpoint = args.output / "best-fp"
    rng = random.Random(args.seed)
    for epoch in range(args.epochs):
        started = perf_counter()
        quarter = 0
        print(f"Epoch {epoch + 1}/{args.epochs}  {len(train_rows)} pairs  {steps} steps", flush=True)
        rng.shuffle(train_rows)
        model.train()
        for step, batch in enumerate(batches(train_rows, args.batch_size), 1):
            inputs = tokenizer(
                [r["src"] for r in batch],
                text_target=[r["zh"] for r in batch],
                return_tensors="pt",
                padding=True,
            ).to(model.device)
            labels = inputs.pop("labels")
            labels[labels == tokenizer.pad_token_id] = -100
            inputs["decoder_input_ids"] = model.prepare_decoder_input_ids_from_labels(labels=labels)
            optimizer.zero_grad(set_to_none=True)
            logits = model(**inputs, use_cache=False).logits
            loss = torch.nn.functional.cross_entropy(
                logits.flatten(0, 1), labels.flatten(), ignore_index=-100, label_smoothing=0.05
            )
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            scheduler.step()
            del logits, loss
            if step not in validate_at:
                continue
            quarter += 1
            scores = evaluate_fp(model, tokenizer, dev, args.eval_batch_size, args.max_eval_length)
            history.append({"epoch": epoch + step / steps, **scores})
            print(
                f"Epoch {epoch + 1}/{args.epochs}  validation {quarter}/{len(validate_at)}  "
                f"step {step}/{steps}  chrF++ {scores['chrf_pp']:.2f}  "
                f"placeholders {scores['placeholder_exact']:.2%}  elapsed {perf_counter() - started:.1f}s",
                flush=True,
            )
            rank = (scores["chrf_pp"], scores["placeholder_exact"])
            if rank > best:
                best = rank
                stale = 0
                model.save_pretrained(checkpoint)
                tokenizer.save_pretrained(checkpoint)
            else:
                stale += 1
                if stale >= 3:
                    print("Stopping after three validations without improvement.", flush=True)
                    break
            model.train()
        if stale >= 3:
            break
    return checkpoint, dev, history, len(train_rows)


def export(args, checkpoint, dev, history, train_size):
    import ctranslate2
    from transformers import MarianMTModel, MarianTokenizer

    model = MarianMTModel.from_pretrained(checkpoint).cuda()
    tokenizer = MarianTokenizer.from_pretrained(checkpoint)
    # Compare both exports at the deployed decoding limit, even after shorter validation.
    fp = evaluate_fp(model, tokenizer, dev, args.eval_batch_size)
    del model
    destination = args.output / "opus-mt-en-zh-cot-ct2-int8"
    converter = ctranslate2.converters.TransformersConverter(
        str(checkpoint), copy_files=["source.spm", "target.spm", "vocab.json"]
    )
    converter.convert(str(destination), quantization="int8")
    engine = Translator(destination, threads=4)
    predictions = []
    for batch in batches(dev, args.batch_size):
        predictions.extend(engine.translate([r["src"] for r in batch], beam=4))
    int8 = metrics(dev, predictions)
    metadata = {
        "base": OPUS,
        "quantization": "int8",
        "seed": args.seed,
        "lr": args.lr,
        "train_size": train_size,
        "dev_size": len(dev),
        "validation": history,
        "fp": fp,
        "int8": int8,
        "chrf_pp_delta_int8_minus_fp": int8["chrf_pp"] - fp["chrf_pp"],
    }
    save_json(destination / "metadata.json", metadata)
    print(metadata)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("models/pilot"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--eval-batch-size", type=int, help="GPU validation batch size (at least 32 by default)")
    parser.add_argument("--max-eval-length", type=int, default=512, help="Quarter-epoch decoding limit")
    parser.add_argument("--epochs", type=int, default=5)
    parser.add_argument("--lr", type=float, default=2e-5)
    args = parser.parse_args()
    if args.eval_batch_size is None:
        args.eval_batch_size = max(args.batch_size, 32)
    if args.eval_batch_size < 1 or not 2 <= args.max_eval_length <= 512:
        parser.error("eval batch size must be positive and max eval length must be between 2 and 512")
    if min(args.batch_size, args.epochs, args.lr) <= 0:
        parser.error("batch size, epochs and learning rate must be positive")
    args.output.mkdir(parents=True, exist_ok=False)
    export(args, *train(args))


if __name__ == "__main__":
    main()
