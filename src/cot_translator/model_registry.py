"""Discover CT2 exports without loading CT2 or disclosing model paths to the panel."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

REQUIRED_FILES = (
    "model.bin", "config.json", "shared_vocabulary.json", "source.spm", "target.spm", "vocab.json",
)
_EXPORT = "opus-mt-en-zh-cot-ct2-int8"


def _signature(path: Path):
    result = []
    for name in REQUIRED_FILES:
        file = path / name
        stat = file.stat()
        if not stat.st_size or not file.is_file():
            raise ValueError(f"Missing or empty model artifact: {name}")
        result.append((file, stat.st_mtime_ns, stat.st_size))
    return tuple(result)


@lru_cache(maxsize=64)
def _digest(signature):
    digest = hashlib.sha256()
    for file, _, size in signature:
        digest.update(file.name.encode() + b"\0" + size.to_bytes(8, "big"))
        with file.open("rb") as stream:
            for chunk in iter(lambda: stream.read(256 * 1024), b""):
                digest.update(chunk)
    if signature != _signature(signature[0][0].parent):
        raise ValueError("Model changed while fingerprinting")
    return digest.hexdigest()


def fingerprint(path: Path) -> str:
    return _digest(_signature(path.resolve()))


@dataclass(frozen=True)
class Model:
    id: str
    path: Path

    @property
    def fingerprint(self):
        return fingerprint(self.path)

    def public(self):
        return {"id": self.id, "label": self.id}


@dataclass(frozen=True)
class Selection:
    model: Model | None
    status: str
    reason: str | None = None
    fallback: Model | None = None

    def public(self):
        info = self.model.public() if self.model else {"id": None, "label": None}
        return {**info, "status": self.status, "reason": self.reason,
                "fallbackId": self.fallback.id if self.fallback else None}


def _priority(model: Model):
    rank = {"v1_full": 0, "pilot_lr2e5": 1}.get(model.id, 2)
    return rank, model.id.casefold(), model.id


class ModelRegistry:
    def __init__(self, models_dir: Path):
        self.root = models_dir.resolve()

    def discover(self):
        candidates = {}
        for folder, dirs, files in os.walk(self.root):
            # A converter may have written all six artifacts before validation.
            dirs[:] = [name for name in dirs if not name.endswith(".staging")]
            if not set(REQUIRED_FILES).issubset(files):
                continue
            path = Path(folder).resolve()
            relative = path.relative_to(self.root)
            if relative.name == _EXPORT and len(relative.parts) > 1:
                relative = relative.parent
            model_id = relative.name if relative.parts else path.name
            candidates[path] = model_id
        override = os.environ.get("COT_MODEL_DIR", "").strip()
        if override:
            candidates.setdefault(Path(override).expanduser().resolve(), "environment")
        models = []
        ids = set()
        for path, name in sorted(candidates.items()):
            try:
                _signature(path)
            except (ValueError, OSError):
                continue
            if name == "auto" or name in ids:
                suffix = hashlib.sha256(os.fsencode(path)).hexdigest()[:12]
                name = f"{name}-{suffix}"
            ids.add(name)
            models.append(Model(name, path))
        return sorted(models, key=_priority)

    def select(self, selection="auto", models=None):
        if models is None:
            models = self.discover()
        fallback = models[0] if models else None
        override = os.environ.get("COT_MODEL_DIR", "").strip()
        if override:
            path = Path(override).expanduser().resolve()
            chosen = next((m for m in models if m.path == path), None)
            if not chosen:
                return Selection(None, "error", "COT_MODEL_DIR is missing or incomplete", fallback)
        elif selection != "auto":
            chosen = next((m for m in models if m.id == selection), None)
            if not chosen:
                return Selection(None, "error", "Saved model is missing or incomplete", fallback)
        else:
            if not fallback:
                return Selection(None, "error", "No complete CT2 model found")
            if fallback.id != "v1_full":
                return Selection(fallback, "fallback", "v1_full unavailable")
            chosen = fallback
        return Selection(chosen, "ok")
