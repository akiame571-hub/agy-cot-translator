"""Short, serialized WAL transactions and atomic versioned settings."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import time
from collections.abc import Iterable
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
        self.write_version = 0
        self._refinement_revision = 0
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
                CREATE TABLE IF NOT EXISTS active_decoder (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    model_fp TEXT, beam_mode INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS refined_blocks (
                    cid TEXT NOT NULL, block_id TEXT NOT NULL, rev TEXT NOT NULL,
                    zh TEXT NOT NULL, source_tag TEXT NOT NULL, created_at INTEGER NOT NULL,
                    PRIMARY KEY (cid, block_id, rev)
                );
                CREATE TABLE IF NOT EXISTS feedback_pairs (
                    block_id TEXT NOT NULL, rev TEXT NOT NULL, cid_hash TEXT NOT NULL,
                    domain TEXT NOT NULL, src_en TEXT NOT NULL, nmt_zh TEXT,
                    refined_zh TEXT NOT NULL, source_tag TEXT NOT NULL,
                    created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
                    PRIMARY KEY (block_id, rev)
                );
            """)
        except BaseException:
            self.db.close()
            raise

    def data_version(self) -> int:
        with self.lock:
            return self.db.execute("PRAGMA data_version").fetchone()[0]

    def publish_decoder(self, model_fp: str | None, beam_mode: int):
        """Let the save-only process look up exact cache keys without scanning models."""
        with self.lock, self.db:
            self.db.execute("""
                INSERT INTO active_decoder VALUES (1, ?, ?)
                ON CONFLICT DO UPDATE SET model_fp=excluded.model_fp, beam_mode=excluded.beam_mode
                WHERE model_fp IS NOT excluded.model_fp OR beam_mode != excluded.beam_mode
            """, (model_fp, beam_mode))

    def active_decoder(self):
        with self.lock:
            return self.db.execute("SELECT model_fp, beam_mode FROM active_decoder").fetchone()

    def peek_many(self, keys: Iterable[CacheKey]) -> dict[CacheKey, dict]:
        """Read without taking a writer lock or counting display as cache use."""
        unique = list(dict.fromkeys(keys))
        results = {}
        with self.lock:
            # Stay below SQLite's legacy 999-parameter limit.
            for start in range(0, len(unique), 190):
                batch = unique[start:start + 190]
                values = ",".join(["(?,?,?,?,?)"] * len(batch))
                rows = self.db.execute(f"""
                    WITH wanted(src_sha256, model_fp, preprocess_ver, policy_ver, beam_mode)
                    AS (VALUES {values})
                    SELECT wanted.*, masked_zh, beam_used FROM wanted
                    JOIN segment_cache USING (src_sha256, model_fp, preprocess_ver, policy_ver, beam_mode)
                """, [value for key in batch for value in key])
                for row in rows:
                    results[CacheKey(*row[:5])] = {
                        "masked_zh": row[5], "beam_used": row[6], "fallbacks": 0, "ms": 0,
                    }
        return results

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
            self.write_version += 1

    def _rows(self):
        return self.db.execute("SELECT count(*) FROM segment_cache").fetchone()[0]

    def get_refined(self, cid: str, block_id: str, rev: str) -> dict | None:
        with self.lock:
            row = self.db.execute(
                "SELECT zh, source_tag, created_at FROM refined_blocks WHERE cid=? AND block_id=? AND rev=?",
                (cid, block_id, rev),
            ).fetchone()
        if row is not None:
            return {"zh": row[0], "sourceTag": row[1], "createdAt": row[2]}
        return None

    def save_refined(self, cid: str, block_id: str, rev: str, src_en: str, nmt_zh: str | None,
                     refined_zh: str, domain: str, *, source_tag="ai-refine", save_for_finetune=True) -> dict:
        from .corpus import HOLDOUT_PREFIXES

        if source_tag not in ("ai-refine", "manual-edit") or not refined_zh.strip():
            raise ValueError("Invalid refinement source or empty translation")
        # A hash cannot be checked against a conversation prefix after the
        # display override has been cleared. Enforce the split before hashing.
        eligible = save_for_finetune and not cid.casefold().startswith(HOLDOUT_PREFIXES)
        cid_hash = hashlib.sha256(cid.encode()).hexdigest()
        with self.lock, self.db:
            now = time.time_ns()
            updated = self.db.execute("""
                INSERT INTO refined_blocks VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(cid, block_id, rev) DO UPDATE SET
                    zh=excluded.zh, source_tag=excluded.source_tag,
                    created_at=max(created_at+1, excluded.created_at)
                WHERE excluded.source_tag != 'ai-refine' OR refined_blocks.source_tag != 'manual-edit'
                RETURNING created_at
            """, (cid, block_id, rev, refined_zh, source_tag, now)).fetchone()
            if updated is None:
                # Still in the same write transaction. Preserve feedback as well as the override.
                zh, created = self.db.execute(
                    "SELECT zh, created_at FROM refined_blocks WHERE cid=? AND block_id=? AND rev=?",
                    (cid, block_id, rev),
                ).fetchone()
                return {"zh": zh, "sourceTag": "manual-edit", "createdAt": created, "preserved": True}
            now, = updated
            if eligible:
                self.db.execute("""
                    INSERT INTO feedback_pairs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(block_id, rev) DO UPDATE SET
                        refined_zh=excluded.refined_zh, updated_at=excluded.updated_at,
                        source_tag=excluded.source_tag, nmt_zh=coalesce(excluded.nmt_zh, feedback_pairs.nmt_zh)
                """, (block_id, rev, cid_hash, domain, src_en, nmt_zh, refined_zh, source_tag, now, now))
            self.write_version += 1
            self._refinement_revision += 1
        return {"zh": refined_zh, "sourceTag": source_tag, "createdAt": now}

    def clear_refined(self, cid: str, block_id: str, rev: str, *, expected_version: int | None = None):
        query = "DELETE FROM refined_blocks WHERE cid=? AND block_id=? AND rev=?"
        params = (cid, block_id, rev)
        if expected_version is not None:
            query += " AND created_at=?"
            params += (expected_version,)
        with self.lock, self.db:
            self.db.execute(query, params)
            self.write_version += 1
            self._refinement_revision += 1

    def refinement_version(self):
        # PRAGMA data_version advances on writes made by other MCP processes.
        return self._refinement_revision, self.data_version()

    def list_feedback(self, limit=None) -> list[dict]:
        if limit is not None and (type(limit) is not int or limit < 0):
            raise ValueError("limit must be a nonnegative integer")
        with self.lock:
            cursor = self.db.execute(
                "SELECT * FROM feedback_pairs ORDER BY updated_at DESC, block_id, rev LIMIT ?",
                (-1 if limit is None else limit,),
            )
            cursor.row_factory = sqlite3.Row
            rows = cursor.fetchall()
        return [dict(row) for row in rows]

    def _feedback_count(self):
        return self.db.execute("SELECT count(*) FROM feedback_pairs").fetchone()[0]

    def feedback_count(self) -> int:
        with self.lock:
            return self._feedback_count()

    def stats(self):
        with self.lock:
            return {"cacheHits": self.hits, "cacheMisses": self.misses, "cacheRows": self._rows(),
                    "feedbackCount": self._feedback_count()}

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
