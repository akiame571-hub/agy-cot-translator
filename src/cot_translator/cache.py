"""Short, serialized WAL transactions and atomic versioned settings."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

from .runtime_text import DECODING_POLICY_VERSION, PREPROCESS_VERSION


class CacheKey(NamedTuple):
    src_sha256: str
    model_fp: str
    preprocess_ver: str
    policy_ver: str
    beam_mode: int


def cache_key(masked: str, model_fp: str, beam_mode: int) -> CacheKey:
    return CacheKey(hashlib.sha256(masked.encode()).hexdigest(), model_fp,
                    PREPROCESS_VERSION, DECODING_POLICY_VERSION, beam_mode)


_WHERE = "src_sha256=? AND model_fp=? AND preprocess_ver=? AND policy_ver=? AND beam_mode=?"


class SegmentCache:
    def __init__(self, data_dir: Path, max_rows: int = 50_000):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.max_rows = max_rows
        self.hits = self.misses = 0
        self.db = sqlite3.connect(data_dir / "cache.sqlite3", check_same_thread=False)
        try:
            if self.db.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() != "wal":
                raise RuntimeError("SQLite could not enable WAL")
            self.db.executescript("""
                PRAGMA synchronous=NORMAL;
                PRAGMA cache_size=-512;
                PRAGMA busy_timeout=5000;
                PRAGMA temp_store=MEMORY;
                CREATE TABLE IF NOT EXISTS segment_cache (
                    src_sha256 TEXT NOT NULL, model_fp TEXT NOT NULL,
                    preprocess_ver TEXT NOT NULL, policy_ver TEXT NOT NULL,
                    beam_mode INTEGER NOT NULL, masked_zh TEXT NOT NULL,
                    beam_used INTEGER NOT NULL, status TEXT NOT NULL CHECK(status='ok'),
                    created_at INTEGER NOT NULL, last_used_at INTEGER NOT NULL, hit_count INTEGER NOT NULL,
                    PRIMARY KEY (src_sha256, model_fp, preprocess_ver, policy_ver, beam_mode)
                );
                CREATE INDEX IF NOT EXISTS last_used ON segment_cache(last_used_at);
            """)
        except BaseException:
            self.db.close()
            raise

    def get(self, key: CacheKey) -> dict | None:
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT masked_zh, beam_used FROM segment_cache WHERE " + _WHERE, key
            ).fetchone()
            if row is None:
                self.misses += 1
                return None
            self.db.execute(
                "UPDATE segment_cache SET hit_count=hit_count+1, last_used_at=? WHERE " + _WHERE,
                (time.time_ns(), *key),
            )
            self.hits += 1
            return {"masked_zh": row[0], "beam_used": row[1], "fallbacks": 0, "ms": 0}

    def put(self, key: CacheKey, result: dict, *, provisional=False):
        """Only the verified, completed masked result may cross this boundary."""
        if (provisional or result.get("status", "ok") != "ok" or result.get("error")
                or result.get("fallbacks") or result.get("fallback") or result.get("truncated")
                or not result.get("masked_zh", "").strip()):
            return
        now = time.time_ns()
        with self.lock, self.db:
            self.db.execute("""
                INSERT INTO segment_cache VALUES (?, ?, ?, ?, ?, ?, ?, 'ok', ?, ?, 0)
                ON CONFLICT DO UPDATE SET masked_zh=excluded.masked_zh,
                    beam_used=excluded.beam_used, last_used_at=excluded.last_used_at
            """, (*key, result["masked_zh"], result["beam_used"], now, now))
            if self._rows() > self.max_rows:
                batch = min(500, max(1, self.max_rows // 100))
                self.db.execute("""
                    DELETE FROM segment_cache WHERE rowid IN (
                        SELECT rowid FROM segment_cache ORDER BY last_used_at LIMIT ?
                    )
                """, (batch,))

    def _rows(self):
        return self.db.execute("SELECT count(*) FROM segment_cache").fetchone()[0]

    def stats(self):
        with self.lock:
            return {"cacheHits": self.hits, "cacheMisses": self.misses, "cacheRows": self._rows()}

    def close(self):
        with self.lock:
            self.db.close()


DEFAULT_SETTINGS = {
    "displayMode": "bilingual", "autoFollow": False, "autoTranslate": True, "beamMode": 2,
    "modelSelection": "auto", "idleTimeoutSec": 75, "showCodeRaw": True,
}


class RevisionConflict(ValueError):
    def __init__(self, revision):
        self.revision = revision
        super().__init__(f"Settings revision conflict (current revision {revision})")


def validate_patch(patch):
    if not isinstance(patch, dict):
        raise ValueError("patch must be an object")
    clean = {}
    for key, value in patch.items():
        if key not in DEFAULT_SETTINGS or type(value) is not type(DEFAULT_SETTINGS[key]):
            raise ValueError(f"Invalid setting or type for {key}")
        if key == "displayMode" and value not in ("bilingual", "zh", "en"):
            raise ValueError("Invalid displayMode")
        if key == "beamMode" and value not in (2, 4):
            raise ValueError("Invalid beamMode")
        if key == "modelSelection" and (not value.strip() or len(value) > 240):
            raise ValueError("Invalid modelSelection")
        if key == "idleTimeoutSec":
            value = max(30, min(300, value))
        clean[key] = value
    return clean


class SettingsStore:
    _lock = threading.RLock()

    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "settings.json"

    def read(self):
        with self._lock:
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                saved = {}
            revision = saved.pop("revision", 0)
            if "modelId" in saved:
                saved.setdefault("modelSelection", saved.pop("modelId"))
            return {**DEFAULT_SETTINGS, **validate_patch(saved), "revision": revision}

    @contextmanager
    def _writer(self):
        # Multiple hosts can start a server against the same directory. Lock a
        # stable file because replacing settings.json changes its file identity.
        with self._lock, self.path.with_suffix(".lock").open("a+b") as lock:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                for attempt in range(8):
                    try:
                        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except PermissionError:
                        if attempt == 7:
                            raise
                        time.sleep(0.01 * 2**attempt)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            # Closing the descriptor releases the OS lock even on exceptions.
            yield

    def update(self, patch: dict, expected_revision: int | None = None):
        with self._writer():
            settings = self.read()
            if expected_revision is not None and (
                type(expected_revision) is not int or settings["revision"] != expected_revision
            ):
                raise RevisionConflict(settings["revision"])
            settings.update(validate_patch(patch))
            settings["revision"] += 1
            temp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                               prefix=".settings-", delete=False)
            try:
                with temp:
                    json.dump(settings, temp, ensure_ascii=False, indent=2)
                    temp.flush()
                    os.fsync(temp.fileno())
                for attempt in range(6):
                    try:
                        os.replace(temp.name, self.path)
                        break
                    except PermissionError:
                        if attempt == 5:
                            raise
                        time.sleep(0.01 * 2**attempt)
            finally:
                Path(temp.name).unlink(missing_ok=True)
            return settings
