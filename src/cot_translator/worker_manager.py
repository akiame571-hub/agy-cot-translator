"""Serialized priority scheduler and containment gate for the lazy CPU process."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path
from typing import NamedTuple

from .cache import CacheKey
from .win32_native import JobObject, ProcessHandle, get_process_memory

PRIORITY_EXPLICIT = 0
PRIORITY_LIVE = 1
PRIORITY_BROWSE = 2


def scheduling_key(priority: int, order_key: int) -> tuple[int, int]:
    return priority, -order_key if priority == PRIORITY_LIVE else order_key


class Tag(NamedTuple):
    model_generation: int
    block_id: str
    rev: str
    incarnation: int = 0


@dataclass
class _Work:
    key: CacheKey
    masked: str
    mapping: dict
    tags: dict[Tag, tuple[int, int]] = field(default_factory=dict)
    detached: set[str] = field(default_factory=set)

    @property
    def rank(self):
        return min(self.tags.values())


@dataclass
class Completion:
    key: CacheKey
    tags: set[Tag]
    result: dict


class WorkerProcess:
    """Only the scheduler writes stdin. The pipe reader lets shutdown interrupt a decode."""

    def __init__(self, cancelled: threading.Event):
        self.cancelled = cancelled
        self.job = self.actual = self.pid = None
        self.responses = queue.Queue()
        env = {
            name: value for name, value in os.environ.items()
            if not name.upper().startswith("ANTIGRAVITY_")
            and name.upper() not in {"SIDECAR_TOKEN", "X_SIDECAR_TOKEN"}
        }
        env["PYTHONPATH"] = os.pathsep.join(
            [str(Path(__file__).resolve().parents[1]), env.get("PYTHONPATH", "")]
        )
        self.proc = subprocess.Popen(
            [sys.executable, "-B", "-u", "-X", "utf8", "-m", "cot_translator.worker"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for line in iter(self.proc.stdout.readline, b""):
                self.responses.put(json.loads(line))
        except (ValueError, OSError):
            pass
        finally:
            self.responses.put(None)

    def send(self, **message):
        self.proc.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
        self.proc.stdin.flush()

    def receive(self, expected, timeout=60):
        deadline = time.monotonic() + timeout
        while not self.cancelled.is_set():
            try:
                reply = self.responses.get(timeout=0.05)
            except queue.Empty:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Worker timed out waiting for {expected}")
                continue
            if reply is None:
                raise RuntimeError(f"Worker exited before {expected}")
            if reply.get("type") == "error":
                raise RuntimeError("Worker " + reply["error"] + " during " + expected)
            if reply.get("type") != expected:
                raise RuntimeError("Unexpected worker reply")
            return reply
        raise InterruptedError("Worker cancelled")

    def start(self, model_dir, intra_threads, idle_timeout):
        hello = self.receive("hello", 10)
        self.pid = hello["pid"]
        if self.pid != self.proc.pid and hello["ppid"] != self.proc.pid:
            raise RuntimeError("Worker PID is not a child of the launcher")
        if os.name == "nt":
            self.actual = ProcessHandle(self.pid)
            self.job = JobObject()
            # The venv launcher can already own a nested job. Start with the
            # innermost process, then add its launcher to the same hierarchy.
            if self.pid != self.proc.pid:
                self.job.assign_handle(self.actual.handle)
            self.job.assign_handle(self.proc._handle)
            if not self.job.is_pid_in_job(self.pid) or not self.job.is_pid_in_job(self.proc.pid):
                raise OSError("Failed to contain the interpreter and launcher in the worker job")
        if self.cancelled.is_set():
            raise InterruptedError()
        self.send(type="load", model_dir=str(model_dir), intra_threads=intra_threads,
                  idle_timeout_sec=max(90, idle_timeout + 15))
        ready = self.receive("ready")
        if ready["pid"] != self.pid or not ready["compute_type"].startswith("int8"):
            raise RuntimeError("Unexpected worker identity or compute type")
        return ready

    def translate(self, work):
        # The child only needs tag names. Protected values stay in the parent.
        self.send(type="translate", id=work.key.src_sha256, masked=work.masked,
                  mapping=dict.fromkeys(work.mapping, ""), beam_mode=work.key.beam_mode,
                  max_pieces=128, max_decode=128)
        reply = self.receive("result", timeout=120)
        if reply["id"] != work.key.src_sha256:
            raise RuntimeError("Mismatched translation reply")
        return reply

    def close(self):
        try:
            if self.proc.poll() is None:
                try:
                    self.send(type="shutdown")
                    self.proc.wait(timeout=0.35)
                except (OSError, subprocess.TimeoutExpired):
                    if self.job:
                        self.job.terminate()
                    if self.actual:
                        self.actual.terminate()
                    self.proc.kill()
            if self.actual and not self.actual.wait(350):
                self.actual.terminate()
                if not self.actual.wait(3000):
                    raise TimeoutError("Worker interpreter failed to exit")
            self.proc.wait(timeout=3)
        finally:
            if self.job:
                self.job.close()
            if self.actual:
                self.actual.close()
            self.proc.stdin.close()
            self.reader.join(timeout=1)
            self.proc.stdout.close()


class WorkerManager:
    def __init__(self, model_dir: Path | None, intra_threads=4, idle_timeout=75, capacity=64):
        self.model_dir = model_dir
        self.intra_threads = intra_threads
        self.idle_timeout = idle_timeout
        self.capacity = capacity
        self.browse_capacity = min(24, max(1, capacity // 2))
        self._orders = count()
        self.model_generation = 1
        self.completed = queue.SimpleQueue()
        self._condition = threading.Condition()
        self._cancel = threading.Event()
        self._pending = {}
        self._active = None
        self._worker = None
        self._closed = False
        self._finished = None
        self._state = "stopped"
        self._error = self._compute = None
        self._scheduler = threading.Thread(target=self._run, name="cot-scheduler", daemon=True)
        self._scheduler.start()

    def submit(self, key: CacheKey, masked: str, mapping: dict, tag: Tag, *, explicit=False,
               priority=PRIORITY_LIVE, order_key=None):
        with self._condition:
            if (self._closed or self._cancel.is_set() or self.model_dir is None
                    or tag.model_generation != self.model_generation):
                return False
            if explicit:
                priority = PRIORITY_EXPLICIT
            active = self._active
            # Never attach a restarted request to its canceled decode.
            if active and active.key == key and active.tags and tag.block_id not in active.detached:
                work = active
            else:
                work = self._pending.get(key)
            if work is None:
                if len(self._pending) >= self.capacity:
                    return False
                if priority == PRIORITY_BROWSE:
                    browsing = sum(w.rank[0] == PRIORITY_BROWSE for w in self._pending.values())
                    if browsing >= self.browse_capacity:
                        return False
                work = self._pending[key] = _Work(key, masked, mapping)
            order = next(self._orders) if order_key is None else order_key
            work.tags[tag] = scheduling_key(priority, order)
            self._condition.notify()
            return True

    def reprioritize(self, tag, priority, order_key):
        with self._condition:
            for work in [self._active, *self._pending.values()]:
                if work and tag in work.tags:
                    work.tags[tag] = scheduling_key(priority, order_key)

    def invalidate(self, tag):
        with self._condition:
            if self._active and tag in self._active.tags:
                del self._active.tags[tag]
                self._active.detached.add(tag.block_id)
            for key, work in list(self._pending.items()):
                work.tags.pop(tag, None)
                if not work.tags:
                    del self._pending[key]

    def set_idle_timeout(self, seconds):
        with self._condition:
            self.idle_timeout = seconds
            self._condition.notify()

    def _remaining(self):
        if self._finished is None:
            return None
        return max(0, self.idle_timeout - (time.monotonic() - self._finished))

    def status(self):
        with self._condition:
            state = self._state
            pid = self._worker.pid if self._worker else None
            remaining = self._remaining() if state == "ready" else None
            info = {"state": state, "pid": pid, "computeType": self._compute,
                    "idleRemainingMs": int(remaining * 1000) if remaining is not None else None,
                    "queued": len(self._pending), "error": self._error,
                    "rssMiB": 0, "peakMiB": 0, "privateMiB": 0}
            if pid:
                try:
                    memory = get_process_memory(pid)
                    info.update(rssMiB=memory.rss_mib, peakMiB=memory.peak_working_set_mib,
                                privateMiB=memory.private_committed_mib)
                except OSError:
                    pass
            return info

    def _next(self):
        with self._condition:
            while not self._cancel.is_set():
                if self._pending:
                    work = min(self._pending.values(), key=lambda w: w.rank)
                    self._active = self._pending.pop(work.key)
                    self._error = None
                    self._state = "busy" if self._worker else "starting"
                    return work
                remaining = self._remaining()
                if self._worker and (remaining == 0 or self._worker.proc.poll() is not None):
                    break
                self._condition.wait(min(remaining, 1) if remaining is not None else None)
            self._state = "stopping"
            return None

    def _stop(self, error=None):
        try:
            if self._worker:
                self._worker.close()
        except (OSError, subprocess.TimeoutExpired) as exc:
            error = f"Worker shutdown failed: {exc}"
        with self._condition:
            self._worker = self._active = self._compute = self._finished = None
            self._error = error
            self._state = "failed" if error else "stopped"
            self._cancel.clear()
            self._condition.notify_all()
            return self._closed

    def _run(self):
        while True:
            work = self._next()
            if work is None:
                if self._stop():
                    return
                continue
            try:
                if not self._worker:
                    worker = WorkerProcess(self._cancel)
                    self._worker = worker
                    ready = worker.start(self.model_dir, self.intra_threads, self.idle_timeout)
                    with self._condition:
                        self._compute = ready["compute_type"]
                        self._state = "busy"
                with self._condition:
                    # Loading can outlast both a viewport and its conversation.
                    decode = bool(work.tags) and not self._cancel.is_set()
                    if decode and self._pending and work.key not in self._pending:
                        best = min(self._pending.values(), key=lambda w: w.rank)
                        if best.rank < work.rank:
                            self._pending[work.key] = work
                            self._active = work = self._pending.pop(best.key)
                result = self._worker.translate(work) if decode else None
                with self._condition:
                    if result is not None and not self._cancel.is_set() and work.tags:
                        self.completed.put(Completion(work.key, set(work.tags), result))
                    self._active = None
                    self._state = "ready"
                    self._finished = time.monotonic()
            except Exception as exc:
                with self._condition:
                    error = None if self._cancel.is_set() else str(exc)[:256]
                    if error:
                        for item in [work, *self._pending.values()]:
                            if item.tags:
                                self.completed.put(Completion(item.key, set(item.tags), {"error": error}))
                        self._pending.clear()
                if self._stop(error):
                    return

    def _unload(self):
        self._pending.clear()
        self._cancel.set()
        self._condition.notify_all()
        self._condition.wait_for(lambda: not self._cancel.is_set())
        while not self.completed.empty():
            self.completed.get_nowait()

    def unload(self):
        with self._condition:
            if not self._closed:
                self._unload()
        return self.status()

    def switch_model(self, model_dir):
        with self._condition:
            if self._closed:
                raise RuntimeError("Worker manager is closed")
            self._unload()
            if self._state == "failed":
                raise RuntimeError(self._error)
            self.model_dir = model_dir
            self.model_generation += 1

    def close(self):
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._unload()
        self._scheduler.join()
