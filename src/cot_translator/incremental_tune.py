"""Audit saved corrections, mix replay, and incrementally train or bundle Marian."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import random
import re
import shutil
import sqlite3
import unicodedata
import uuid
import zipfile
from collections import Counter, defaultdict, deque
from contextlib import closing, contextmanager
from pathlib import Path

from .colab_jobs.common import OPUS, batches, save_json
from .colab_jobs.finetune_opus import evaluate_fp, metrics
from .corpus import HOLDOUT_PREFIXES, domain_tag, normalized
from .inference import Translator
from .model_registry import REQUIRED_FILES
from .protect import PLACEHOLDER_RE, mask, segment, verify_placeholders
from .sanitize import SanitizationAudit

DEFAULT_DB = Path.home() / ".gemini/antigravity/plugin_data/cot-translator/cache.sqlite3"
MODEL_DIR = "opus-mt-en-zh-cot-ct2-int8"
TRAIN = "incremental_train.jsonl"
DEV = "incremental_dev.jsonl"
AUDIT = "incremental_audit.json"
FIELDS = {"id", "conversation", "split", "domain", "src", "zh"}


@contextmanager
def _staging(output: Path):
    if output.exists():
        raise FileExistsError(f"Choose a fresh output directory: {output}")
    stage = output.with_name(f".{output.name}-{uuid.uuid4().hex}.staging")
    stage.mkdir(parents=True)
    try:
        yield stage
        stage.rename(output)
    except BaseException:
        shutil.rmtree(stage)
        raise


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _lines(path: Path):
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def _feedback(db: Path):
    # Snapshot just the training fields, then release the WAL reader before
    # masking or looking through replay. Never create an empty DB on a typo.
    with closing(sqlite3.connect(db.resolve(strict=True).as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute("""
            SELECT cid_hash, src_en, refined_zh FROM feedback_pairs
            ORDER BY updated_at DESC, block_id, rev
        """).fetchall()


def _mask_pair(src: str, zh: str) -> tuple[str, str] | None:
    """Give exact copies of each protected source atom its original tag in Chinese."""
    masked, mapping = mask(src)
    tags = defaultdict(deque)
    for tag, atom in mapping.items():
        tags[atom].append(tag)
    if tags:
        # Longest first for nested strings. Han characters often touch an
        # identifier directly, so a Unicode word boundary is inappropriate.
        atoms = "|".join(re.escape(s) for s in sorted(tags, key=len, reverse=True))
        pattern = re.compile(r"(?<![A-Za-z0-9_])(?:" + atoms + r")(?![A-Za-z0-9_])")
        parts = []
        start = 0
        for match in pattern.finditer(zh):
            prose = zh[start:match.start()]
            if not tags[match[0]] or PLACEHOLDER_RE.search(prose):
                return None
            parts.extend((prose, tags[match[0]].popleft()))
            start = match.end()
        if any(tags.values()) or PLACEHOLDER_RE.search(zh, start):
            return None
        zh = "".join(parts) + zh[start:]
    # A new code span, path or identifier in the translation has no source
    # counterpart. Never ship its raw value in a training example.
    if mask(PLACEHOLDER_RE.sub(" ", zh))[1] or not verify_placeholders(masked, zh):
        return None
    return masked, zh


def _source_keys(src: str) -> set[str]:
    # A short multi-sentence correction may contain a single sealed sentence.
    # Source tags are already masked. Keep them intact while finding boundaries.
    keys = {normalized(src)}
    keys.update(normalized(part.masked) for part in segment(src))
    return keys - {""}


def _holdout(paths: list[Path]) -> tuple[set[str], set[str]]:
    sources = set()
    conversations = set()
    for path in paths:
        for row in _lines(path):
            sources.add(normalized(row["src"]))
            cid = row.get("conversation", "")
            if cid:
                conversations.add("c" + _sha(cid.encode())[:16])
    if not sources:
        raise ValueError("Cannot check sealed sources. Supply --holdout path/to/sealed_holdout.jsonl")
    return sources, conversations


def _length_check(tokenizer_dir: Path | None):
    if tokenizer_dir is None and importlib.util.find_spec("sentencepiece") is not None:
        for name in ("v1_full", "pilot_lr2e5", "pilot_lr1e5"):
            candidate = Path("models") / name / MODEL_DIR
            if all((candidate / file).is_file() for file in ("source.spm", "target.spm")):
                tokenizer_dir = candidate
                break
    if tokenizer_dir is None:
        # A conservative bound when exporting on a machine with no model or
        # ML dependencies. Allow a leading SentencePiece boundary and EOS.
        return lambda src, zh: all(len(unicodedata.normalize("NFKC", s)) + 2 <= 512 for s in (src, zh))
    from sentencepiece import SentencePieceProcessor

    source = SentencePieceProcessor(model_file=str(tokenizer_dir / "source.spm"))
    target = SentencePieceProcessor(model_file=str(tokenizer_dir / "target.spm"))
    return lambda src, zh: len(source.encode(src)) < 512 and len(target.encode(zh)) < 512


def _aligned(src: str, zh: str) -> bool:
    en_prose = PLACEHOLDER_RE.sub("", src).strip()
    zh_prose = PLACEHOLDER_RE.sub("", zh).strip()
    return bool(verify_placeholders(src, zh)
                and re.search(r"[A-Za-z]{2,}", en_prose)
                and re.search(r"[\u3400-\u9fff]", zh_prose)
                and 0.1 <= len(zh_prose) / len(en_prose) <= 2
                and len(re.split(r"\n\s*\n", src)) == len(re.split(r"\n\s*\n", zh)))


def export_pairs(args) -> dict:
    if args.output.exists():
        raise FileExistsError("Choose a fresh output directory")
    holdouts = set(Path("data").glob("*/local/sealed_holdout.jsonl"))
    if not holdouts:
        root = Path(__file__).resolve().parents[2]
        holdouts.update((root / "data").glob("*/local/sealed_holdout.jsonl"))
    holdouts.update(args.holdout)
    sealed, sealed_cids = _holdout(sorted(holdouts))
    audit = SanitizationAudit()
    dropped = Counter()
    dev_sources, dev_cids, seen = set(), set(), set()
    fits = _length_check(args.tokenizer_dir)

    def prepare(source, target, cid, split):
        if not isinstance(source, str) or not isinstance(target, str):
            dropped["invalid_text"] += 1
            return None
        if not audit.accept(source + "\n" + target):
            dropped["privacy"] += 1
            return None
        src, zh = source.strip(), target.strip()
        if split == "feedback":
            pair = _mask_pair(src, zh)
            if pair is None:
                dropped["protected_span_mismatch"] += 1
                return None
            src, zh = pair
        elif mask(PLACEHOLDER_RE.sub(" ", src))[1] or mask(PLACEHOLDER_RE.sub(" ", zh))[1]:
            dropped["unmasked_distilled"] += 1
            return None
        if not fits(src, zh):
            dropped["overlength"] += 1
            return None
        if not _aligned(src, zh):
            dropped["misaligned"] += 1
            return None
        keys = _source_keys(src)
        if cid in sealed_cids or keys & sealed:
            dropped["sealed_holdout"] += 1
            return None
        if split != "dev_eval" and (cid in dev_cids or keys & dev_sources):
            dropped["dev_overlap"] += 1
            return None
        key = normalized(src)
        if key in seen:
            dropped["duplicate"] += 1
            return None
        seen.add(key)
        if split == "dev_eval":
            dev_sources.update(keys)
            dev_cids.add(cid)
        return {"id": "s" + _sha(src.encode())[:16], "conversation": cid, "split": split,
                "src": src, "zh": zh, "domain": domain_tag(source)}

    def distilled(path, split):
        if not path:
            return []
        result = []
        for row in _lines(path):
            if row.get("split") != split:
                dropped["other_split"] += 1
                continue
            cid = row.get("conversation") or split
            if cid.casefold().startswith(HOLDOUT_PREFIXES):
                dropped["sealed_holdout"] += 1
                continue
            if not re.fullmatch("c[0-9a-f]{16}", cid):
                cid = "c" + _sha(cid.encode())[:16]
            pair = prepare(row.get("src"), row.get("zh"), cid, split)
            if pair:
                result.append(pair)
        return result

    dev = distilled(args.dev, "dev_eval")
    if args.dev and not dev:
        raise ValueError("No usable dev_eval pairs")
    feedback = []
    rows = _feedback(args.db)
    for row in rows:
        digest = row["cid_hash"]
        if not re.fullmatch("[0-9a-f]{64}", digest):
            dropped["invalid_cid_hash"] += 1
            continue
        pair = prepare(row["src_en"], row["refined_zh"], "c" + digest[:16], "feedback")
        if pair:
            feedback.append(pair)
    if len(feedback) < args.min_pairs:
        raise ValueError(f"Need at least {args.min_pairs} accepted feedback pairs, got {len(feedback)}. "
                         f"Drops: {dict(dropped)}")
    pool = distilled(args.replay_pool, "replay_general")
    rng = random.Random(args.seed)
    requested = round(len(feedback) * args.replay_ratio)
    replay = rng.sample(pool, min(requested, len(pool)))
    train = feedback + replay
    rng.shuffle(train)
    splits = {TRAIN: train}
    if dev:
        splits[DEV] = dev
    report = {
        **audit.verify(splits), "seed": args.seed, "feedback_total": len(rows),
        "feedback_count": len(feedback), "replay_count": len(replay), "replay_requested": requested,
        "replay_ratio": args.replay_ratio, "rejections": dict(sorted(dropped.items())),
        "sealed_sources_checked": len(sealed), "sha256": {},
    }
    with _staging(args.output) as stage:
        for name, pairs in splits.items():
            save_json(stage / name, pairs, lines=True)
            report["sha256"][name] = _sha((stage / name).read_bytes())
        save_json(stage / AUDIT, report)
    return report


def _read_audited(data: Path):
    """Validate exactly the bytes that will be bundled or consumed by training."""
    audit = json.loads((data / AUDIT).read_text(encoding="utf-8"))
    if audit.get("passed") is not True:
        raise ValueError("A passing incremental_audit.json is required")
    # The report travels with the dataset. Reject arbitrary extra fields
    # before they can smuggle local paths or raw examples into the zip.
    fields = {
        "passed", "seed", "feedback_total", "feedback_count", "replay_count", "replay_requested",
        "replay_ratio", "rejections", "sealed_sources_checked", "sha256", "audited_rows",
        "dropped", "dropped_by_reason", "surviving_emails", "surviving_raw_usernames",
        "surviving_secret_patterns",
    }
    if set(audit) != fields or not audit["sealed_sources_checked"]:
        raise ValueError("Invalid or incomplete incremental audit")
    SanitizationAudit().verify({"audit": [audit]})
    names = [TRAIN, DEV] if (data / DEV).exists() else [TRAIN]
    if set(audit.get("sha256", {})) != set(names):
        raise ValueError("Missing or inconsistent incremental audit")
    files, rows = {}, {}
    for name in names:
        raw = (data / name).read_bytes()
        if _sha(raw) != audit["sha256"][name]:
            raise ValueError("Data changed after the incremental audit")
        items = [json.loads(line) for line in raw.splitlines() if line.strip()]
        allowed = {"dev_eval"} if name == DEV else {"feedback", "replay_general"}
        if (not items or len(items) != audit["audited_rows"][name]
                or any(set(r) != FIELDS or r["split"] not in allowed or not _aligned(r["src"], r["zh"])
                       for r in items)):
            raise ValueError("Invalid incremental data schema or count")
        files[name], rows[name] = raw, items
    feedback_count = sum(r["split"] == "feedback" for r in rows[TRAIN])
    if not feedback_count or audit["feedback_count"] != feedback_count:
        raise ValueError("Inconsistent feedback count")
    train_cids = {row["conversation"] for row in rows[TRAIN]}
    if any(row["conversation"] in train_cids for row in rows.get(DEV, [])):
        raise ValueError("Training and validation conversations overlap")
    SanitizationAudit().verify(rows)
    return audit, files, rows[TRAIN], rows.get(DEV, [])


def bundle(args):
    audit, files, _, _ = _read_audited(args.data)
    root = Path(__file__).resolve().parents[2]
    if not (root / "pyproject.toml").is_file():
        root = Path.cwd()
    package = root / "src/cot_translator"
    if not (package / "incremental_tune.py").is_file():
        raise ValueError("Run colab-bundle from a cot-translator checkout")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        raise FileExistsError("Choose a fresh bundle filename")
    temporary = args.output.with_name(f".{args.output.name}-{uuid.uuid4().hex}.tmp")
    try:
        with zipfile.ZipFile(temporary, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(root / "pyproject.toml", "pyproject.toml")
            for directory in (package, package / "colab_jobs"):
                for path in sorted(directory.glob("*.py")):
                    if not path.is_symlink() and path.resolve().is_relative_to(package):
                        archive.write(path, path.relative_to(root).as_posix())
            for name, raw in files.items():
                archive.writestr("export/" + name, raw)
            archive.writestr("export/" + AUDIT, json.dumps(audit, indent=2))
        temporary.rename(args.output)
    finally:
        temporary.unlink(missing_ok=True)
    print("After extracting the zip in Colab, run in its root directory:")
    print("!python -m pip install -q '.[train]'")
    print(f"!cot-tune local --data export --base-checkpoint {OPUS} --output models/v1_tuned --device cuda")


def _microbatches(group, batch_size):
    """Bound padded logits and activations while retaining the requested update size."""
    batch = []
    longest = 0
    for row in group:
        length = max(len(row["input_ids"]), len(row["labels"]))
        if batch and (len(batch) >= batch_size or max(longest, length) * (len(batch) + 1) > 512):
            yield batch
            batch = []
            longest = 0
        batch.append(row)
        longest = max(longest, length)
    if batch:
        yield batch


def _train(args, train, dev, checkpoint):
    import torch
    from transformers import DataCollatorForSeq2Seq, MarianMTModel, MarianTokenizer, set_seed

    cuda = args.device == "cuda"
    if cuda and not torch.cuda.is_available():
        raise RuntimeError("CUDA is unavailable. Pass --device cpu for explicit CPU training.")
    if args.bf16 and not torch.cuda.is_bf16_supported():
        raise RuntimeError("This GPU does not support BF16")
    set_seed(args.seed)
    rng = random.Random(args.seed)
    tokenizer = MarianTokenizer.from_pretrained(args.base_checkpoint)
    model = MarianMTModel.from_pretrained(args.base_checkpoint).to(args.device)
    if cuda:
        model.gradient_checkpointing_enable()
        torch.cuda.reset_peak_memory_stats()
    limit = min(512, model.config.max_position_embeddings)

    def encode(row):
        pair = tokenizer(row["src"], text_target=row["zh"])
        if max(len(pair["input_ids"]), len(pair["labels"])) > limit:
            raise ValueError("Overlength pair. Re-export with --tokenizer-dir pointing at the checkpoint.")
        return dict(pair)

    encoded = [encode(r) for r in train]
    for row in dev:
        encode(row)
    collate = DataCollatorForSeq2Seq(tokenizer, model=model, return_tensors="pt")
    use_bf16 = cuda and (args.bf16 or not args.fp16 and torch.cuda.is_bf16_supported())
    dtype = torch.bfloat16 if use_bf16 else torch.float16
    scaler = torch.amp.GradScaler("cuda", enabled=cuda and dtype == torch.float16)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01, foreach=False)
    best = None
    history = []
    for epoch in range(args.epochs):
        rng.shuffle(encoded)
        model.train()
        for group in batches(encoded, args.batch_size * args.grad_accum):
            optimizer.zero_grad(set_to_none=True)
            tokens = sum(len(row["labels"]) for row in group)
            for batch in _microbatches(group, args.batch_size):
                weight = sum(len(row["labels"]) for row in batch) / tokens
                inputs = collate(batch).to(args.device)
                with torch.autocast(device_type=args.device, dtype=dtype, enabled=cuda):
                    loss = model(**inputs, use_cache=False).loss * weight
                scaler.scale(loss).backward()
                del loss, inputs
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(optimizer)
            scaler.update()
        optimizer.zero_grad(set_to_none=True)
        scores = evaluate_fp(model, tokenizer, dev, batch_size=1) if dev else {}
        print(f"Epoch {epoch + 1}/{args.epochs}  {len(train)} pairs  {scores}", flush=True)
        if dev:
            history.append({"epoch": epoch + 1, **scores})
        rank = (scores.get("chrf_pp", epoch), scores.get("placeholder_exact", 0))
        if best is None or rank > best:
            best = rank
            model.save_pretrained(checkpoint)
            tokenizer.save_pretrained(checkpoint)
    return {
        "validation": history, "precision": str(dtype) if cuda else "float32",
        "peak_cuda_mib": torch.cuda.max_memory_allocated() / 2**20 if cuda else 0,
    }


def _convert(checkpoint, destination, dev):
    import ctranslate2

    converter = ctranslate2.converters.TransformersConverter(
        str(checkpoint), copy_files=["source.spm", "target.spm", "vocab.json"]
    )
    converter.convert(str(destination), quantization="int8")
    if any(not (destination / name).stat().st_size for name in REQUIRED_FILES):
        raise ValueError("Empty CT2 model artifact")
    if dev:
        engine = Translator(destination, threads=4)
        predictions = []
        for batch in batches(dev, 8):
            predictions.extend(engine.translate([r["src"] for r in batch], beam=4))
        return metrics(dev, predictions)
    return None


def local(args):
    audit, _, train, dev = _read_audited(args.data)
    with _staging(args.output) as stage:
        checkpoint = stage / "best-fp"
        destination = stage / MODEL_DIR
        summary = _train(args, train, dev, checkpoint)
        scores = _convert(checkpoint, destination, dev)
        metadata = {
            "parent_checkpoint": args.base_checkpoint, "feedback_count": audit["feedback_count"],
            "train_size": len(train), "dev_size": len(dev), "int8": scores, "quantization": "int8",
            "seed": args.seed, "lr": args.lr, "epochs": args.epochs,
            "batch_size": args.batch_size, "grad_accum": args.grad_accum, **summary,
        }
        save_json(destination / "metadata.json", metadata)
    print(json.dumps(metadata, indent=2))


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog="cot-tune", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="Audit feedback and sample general replay")
    export.add_argument("--db", type=Path, default=DEFAULT_DB)
    export.add_argument("--output", type=Path, default=Path("export"), help="Fresh export directory")
    export.add_argument("--replay-pool", type=Path)
    export.add_argument("--replay-ratio", type=float, default=2.0, help="Replay rows per feedback row")
    export.add_argument("--dev", type=Path)
    export.add_argument("--min-pairs", type=int, default=10)
    export.add_argument("--seed", type=int, default=42)
    export.add_argument("--tokenizer-dir", type=Path, help="Use source.spm and target.spm for the 512-piece bound")
    export.add_argument("--holdout", type=Path, action="append", default=[],
                        help="Additional sealed_holdout.jsonl (also checks data/*/local automatically)")
    tune = commands.add_parser("local", help="Train on a CUDA GPU or an explicitly selected CPU")
    tune.add_argument("--data", type=Path, required=True)
    tune.add_argument("--base-checkpoint", default=OPUS)
    tune.add_argument("--output", type=Path, required=True)
    tune.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    tune.add_argument("--lr", type=float, default=1e-5)
    tune.add_argument("--epochs", type=int, default=3)
    tune.add_argument("--batch-size", type=int, default=8)
    tune.add_argument("--grad-accum", type=int, default=2)
    tune.add_argument("--seed", type=int, default=42)
    precision = tune.add_mutually_exclusive_group()
    precision.add_argument("--fp16", action="store_true")
    precision.add_argument("--bf16", action="store_true")
    cloud = commands.add_parser("colab-bundle", help="Zip only the audited export and package sources")
    cloud.add_argument("--data", type=Path, required=True)
    cloud.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "export":
        if args.min_pairs < 1 or not math.isfinite(args.replay_ratio) or args.replay_ratio < 0:
            parser.error("min-pairs must be positive and replay-ratio finite and nonnegative")
    if args.command == "local":
        if not math.isfinite(args.lr) or min(args.lr, args.epochs, args.batch_size, args.grad_accum) <= 0:
            parser.error("learning rate, epochs, batch size and gradient accumulation must be positive")
        if args.device == "cpu" and (args.fp16 or args.bf16):
            parser.error("AMP flags require CUDA")
    return args


def main(argv=None):
    args = parse_args(argv)
    if args.command == "export":
        print(json.dumps(export_pairs(args), indent=2))
    elif args.command == "local":
        local(args)
    else:
        bundle(args)


if __name__ == "__main__":
    main()
