import importlib.util
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from cot_translator import win32_native as native
from cot_translator.cache import cache_key
from cot_translator.worker import Decoder, _clean
from cot_translator.worker_manager import (
    PRIORITY_BROWSE, PRIORITY_EXPLICIT, PRIORITY_LIVE, Tag, WorkerManager, WorkerProcess,
)

PILOT = Path("models/pilot_lr2e5/opus-mt-en-zh-cot-ct2-int8")
real = pytest.mark.skipif(
    not (PILOT / "model.bin").exists() or not all(
        importlib.util.find_spec(name) for name in ("ctranslate2", "sentencepiece")
    ), reason="local CT2 pilot required",
)
windows = pytest.mark.skipif(os.name != "nt", reason="Windows job and sharing contracts")


@windows
@pytest.mark.parametrize("code", [5, 1314])
def test_restricted_token_skips_working_set_cap(monkeypatch, capsys, code):
    def denied(*args):
        native.ct.set_last_error(code)
        return 0

    monkeypatch.setattr(native, "_set_ws", denied)
    assert native.limit_working_set(168) is False
    captured = capsys.readouterr()
    assert not captured.out
    assert f"WinError {code}" in captured.err and len(captured.err) < 160


@windows
def test_working_set_cap_success_and_unexpected_failure(monkeypatch):
    monkeypatch.setattr(native, "_set_ws", lambda *args: 1)
    assert native.limit_working_set(168) is True

    def invalid_parameter(*args):
        native.ct.set_last_error(87)
        return 0

    monkeypatch.setattr(native, "_set_ws", invalid_parameter)
    with pytest.raises(OSError) as error:
        native.limit_working_set(168)
    assert error.value.winerror == 87


def test_process_memory_and_shared_reads(work_dir):
    memory = native.get_process_memory()
    assert memory.peak_working_set_mib >= memory.rss_mib > 0
    assert native.get_process_memory(os.getpid()).rss_mib > 0
    if os.name == "nt":
        assert memory.private_committed_mib > 0
    source = work_dir / "stream"
    with source.open("wb") as writer:
        writer.write(b"a")
        writer.flush()
        with native.open_shared_read(source) as reader:
            identity = native.get_file_identity(reader)
            assert reader.read() == b"a"
            writer.write(b"b")
            writer.flush()
            assert reader.read() == b"b"
    with native.open_shared_read(source) as reader:
        target = source.rename(work_dir / "moved")
        assert reader.read() == b"ab"
        with native.open_shared_read(target) as reopened:
            assert identity == native.get_file_identity(reopened)


@windows
def test_job_close_kills_launcher_and_real_interpreter_before_load():
    worker = WorkerProcess(threading.Event())
    try:
        hello = worker.receive("hello")
        pid = hello["pid"]
        assert pid == worker.proc.pid or hello["ppid"] == worker.proc.pid
        assert native.get_process_memory(pid).rss_mib < 40
        assert native.get_process_memory(worker.proc._handle).rss_mib > 0
        actual = native.ProcessHandle(pid)
        try:
            with native.JobObject() as job:
                if pid != worker.proc.pid:
                    job.assign_pid(pid)
                job.assign_handle(worker.proc._handle)
                assert job.is_pid_in_job(pid) and job.is_pid_in_job(worker.proc.pid)
                assert worker.responses.empty() and not actual.wait(40)
            assert actual.wait(3000)
            worker.proc.wait(timeout=3)
            assert worker.proc.poll() is not None
        finally:
            actual.close()
    finally:
        worker.close()


@windows
def test_containment_failure_prevents_load_and_cleans_up(monkeypatch):
    loaded = []
    original = WorkerProcess.send

    def capture(self, **message):
        loaded.append(message["type"])
        return original(self, **message)

    def fail(self, handle):
        raise OSError("nested job denied")

    monkeypatch.setattr(WorkerProcess, "send", capture)
    monkeypatch.setattr(native.JobObject, "assign_handle", fail)
    manager = WorkerManager(PILOT)
    try:
        assert manager.submit(cache_key("Test", "fake", 2), "Test", {}, Tag(1, "a", "r"))
        assert "nested job" in manager.completed.get(timeout=5).result["error"]
        wait_until(lambda: manager.status()["state"] == "failed")
        assert "load" not in loaded and manager.status()["rssMiB"] == 0
    finally:
        manager.close()


def test_priority_bounded_queue_and_stale_waiters(monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def start(self, model_dir, intra_threads, idle_timeout):
        return {"compute_type": "int8"}

    def translate(self, work):
        calls.append(work.masked)
        entered.set()
        assert release.wait(timeout=5)
        return {"masked_zh": work.masked}

    monkeypatch.setattr(WorkerProcess, "start", start)
    monkeypatch.setattr(WorkerProcess, "translate", translate)
    manager = WorkerManager(PILOT, capacity=2)
    try:
        def submit(text, explicit=False):
            return manager.submit(cache_key(text, "fp", 2), text, {}, Tag(1, text, "r"), explicit=explicit)

        assert submit("running") and entered.wait(timeout=5)
        assert submit("background") and submit("manual", explicit=True)
        assert not submit("overflow")
        manager.invalidate(Tag(1, "running", "r"))
        release.set()
        assert manager.completed.get(timeout=5).result["masked_zh"] == "manual"
        assert manager.completed.get(timeout=5).result["masked_zh"] == "background"
        assert calls == ["running", "manual", "background"]
    finally:
        release.set()
        manager.close()


def wait_until(predicate, timeout=8):
    start = time.monotonic()
    while not predicate():
        assert time.monotonic() - start < timeout
        time.sleep(0.02)


@pytest.fixture
def scheduler(monkeypatch):
    starting, loaded = threading.Event(), threading.Event()
    decoding, release = threading.Event(), threading.Event()
    calls = []

    class FakeWorker:
        def __init__(self, cancel):
            self.pid = None
            self.proc = SimpleNamespace(poll=lambda: None)

        def start(self, *args):
            starting.set()
            assert loaded.wait(5)
            return {"compute_type": "int8"}

        def translate(self, work):
            calls.append(work.masked)
            decoding.set()
            assert release.wait(5)
            return {"masked_zh": work.masked, "attempt": len(calls)}

        def close(self):
            pass

    monkeypatch.setattr("cot_translator.worker_manager.WorkerProcess", FakeWorker)
    manager = WorkerManager(PILOT, capacity=8)

    def submit(text, priority=PRIORITY_LIVE, tag=None):
        return manager.submit(cache_key(text, "fp", 2), text, {}, tag or Tag(1, text, "r"),
                              priority=priority)

    try:
        yield SimpleNamespace(manager=manager, submit=submit, calls=calls, starting=starting, loaded=loaded,
                              decoding=decoding, release=release)
    finally:
        loaded.set()
        release.set()
        manager.close()


def test_cancel_during_startup_skips_decode_and_accepts_next_request(scheduler):
    s = scheduler
    assert s.submit("gone") and s.starting.wait(5)
    s.manager.invalidate(Tag(1, "gone", "r"))
    assert s.submit("next")
    s.loaded.set()
    s.release.set()
    assert s.manager.completed.get(timeout=5).tags == {Tag(1, "next", "r")}
    assert s.calls == ["next"]


def test_new_live_work_preempts_history_while_model_is_loading(scheduler):
    s = scheduler
    assert s.submit("history", PRIORITY_BROWSE) and s.starting.wait(5)
    assert s.submit("live")
    s.loaded.set()
    s.release.set()
    assert s.manager.completed.get(timeout=5).result["masked_zh"] == "live"
    assert s.manager.completed.get(timeout=5).result["masked_zh"] == "history"


@pytest.mark.parametrize("shared", [True, False])
def test_restarted_same_revision_cannot_join_its_old_decode(scheduler, shared):
    s = scheduler
    old, new = Tag(1, "a", "r", 1), Tag(1, "a", "r", 2)
    s.loaded.set()
    assert s.submit("same", tag=old) and s.decoding.wait(5)
    if shared:
        assert s.submit("same", tag=Tag(1, "other", "r"))
    s.manager.invalidate(old)
    assert s.submit("same", tag=new)
    s.release.set()
    if shared:
        assert s.manager.completed.get(timeout=5).tags == {Tag(1, "other", "r")}
    completion = s.manager.completed.get(timeout=5)
    assert completion.tags == {new} and completion.result["attempt"] == 2
    assert s.calls == ["same", "same"]


def test_per_tag_promotion_demotion_newest_live_and_reserved_capacity(scheduler):
    s = scheduler
    s.loaded.set()
    assert s.submit("running") and s.decoding.wait(5)
    for index in range(4):
        assert s.submit(f"browse{index}", PRIORITY_BROWSE)
    assert not s.submit("overflow", PRIORITY_BROWSE)
    manual, live = Tag(1, "manual", "r"), Tag(1, "live", "r")
    assert s.submit("browse1", PRIORITY_EXPLICIT, manual)
    assert s.submit("browse1", PRIORITY_LIVE, live)
    assert s.submit("browse3", PRIORITY_LIVE, Tag(1, "promoted", "r"))
    s.manager.invalidate(manual)
    s.manager.invalidate(live)
    assert s.submit("old")
    assert s.submit("manual1", PRIORITY_EXPLICIT)
    assert s.submit("new")
    assert s.submit("manual2", PRIORITY_EXPLICIT)
    s.release.set()
    results = [s.manager.completed.get(timeout=5) for _ in range(9)]
    assert s.calls == ["running", "manual1", "manual2", "new", "old", "browse3",
                       "browse0", "browse1", "browse2"]
    assert len(results[5].tags) == 2
    assert results[7].tags == {Tag(1, "browse1", "r")}


def test_bounded_decode_missing_eos_local_retries_and_parent_tag_reassembly():
    decoder = Decoder.__new__(Decoder)
    decoder.source = SimpleNamespace(encode=lambda text, out_type: text.split())
    decoder.target = SimpleNamespace(decode=lambda tokens: " ".join(tokens))
    calls = []

    def translate(batch, **options):
        assert len(batch) == 1 and len(batch[0]) <= options["max_input_length"] == 4
        assert options["return_end_token"] and options["max_decoding_length"] == 128
        tokens = batch[0]
        calls.append((tokens, options["beam_size"]))
        if tokens[0] == "Check" and options["beam_size"] == 2:
            tokens = tokens[:-1]
        return [SimpleNamespace(hypotheses=[tokens])]

    decoder.engine = SimpleNamespace(translate_batch=translate)
    text = "Check [T0] now  Find [T1] here"
    command = {"id": 1, "masked": text, "mapping": {"[T0]": "CPU", "[T1]": "GPU"},
               "beam_mode": 2, "max_pieces": 4, "max_decode": 400}
    result = decoder.translate(command)
    assert result["masked_zh"] == text and result["retries"] == 1
    assert [beam for _, beam in calls] == [2, 4, 2]
    assert calls[-1][0][1] == "[T0]"
    decoder.source = SimpleNamespace(encode=lambda text, out_type: list(text))
    result = decoder.translate(dict(command, masked="x" * 100, mapping={}))
    assert result["fallback"] and result["retries"] == 0 and len(calls) == 3


@pytest.mark.parametrize("name", ["torch", "transformers"])
def test_worker_rejects_training_modules(monkeypatch, name):
    monkeypatch.setitem(sys.modules, name, object())
    with pytest.raises(RuntimeError):
        _clean()


@real
def test_real_pilot_stress_both_beams_retries_and_peak():
    worker = WorkerProcess(threading.Event())
    try:
        ready = worker.start(PILOT, 4, 75)
        assert ready["compute_type"].startswith("int8")
        if os.name == "nt":
            assert worker.job.is_pid_in_job(ready["pid"])
            assert worker.job.is_pid_in_job(worker.proc.pid)
        peaks = [ready["memory"]["peak_working_set_mib"]]
        sizes = []
        retries = 0
        for i in range(8):
            text = ("I should verify the current architecture and determine which model is most "
                    "appropriate before attempting to change the code, ") * (10 + i) + "before the final review."
            worker.send(type="translate", id=i, masked=text, mapping={}, beam_mode=(2, 4)[i % 2],
                        max_pieces=128, max_decode=1 if i == 2 else 128)
            result = worker.receive("result")
            sizes.append(result["input_pieces"])
            assert sizes[-1] >= 200 and result["parts"] >= 2
            assert result["masked_zh"] and result["id"] == i
            if i == 2:
                assert result["fallback"] and result["beam_used"] == 4
            retries += result["retries"]
            peaks.append(result["memory"]["peak_working_set_mib"])
        # A successful ready and each result both require the worker's _clean guard.
        print(f"pilot {min(sizes)}–{max(sizes)} input pieces, {retries} retries, "
              f"lifetime peak {max(peaks):.4f} MiB")
        assert retries > 0
        if os.name == "nt":
            assert max(peaks) <= 175
    finally:
        worker.close()


@real
def test_worker_backup_watchdog():
    worker = WorkerProcess(threading.Event())
    try:
        hello = worker.receive("hello")
        if os.name == "nt":
            worker.job = native.JobObject()
            if hello["pid"] != worker.proc.pid:
                worker.job.assign_pid(hello["pid"])
            worker.job.assign_handle(worker.proc._handle)
        worker.send(type="load", model_dir=str(PILOT), intra_threads=4, idle_timeout_sec=0.2)
        worker.receive("ready")
        assert worker.proc.wait(timeout=5) == 0
    finally:
        worker.close()


@real
def test_manager_dedup_idle_switch_and_stale_generation():
    manager = WorkerManager(PILOT, idle_timeout=0.4)
    key = cache_key("Check [T0].", "fp", 2)
    try:
        for identity in ("a", "b", "c"):
            assert manager.submit(key, "Check [T0].", {"[T0]": "CPU"}, Tag(1, identity, "r"))
        manager.invalidate(Tag(1, "c", "r"))
        result = manager.completed.get(timeout=10)
        assert {tag.block_id for tag in result.tags} == {"a", "b"}
        assert manager.status()["rssMiB"] > 0
        wait_until(lambda: manager.status()["state"] == "stopped")
        assert manager.status()["rssMiB"] == 0
        long = "Test the behavior of the algorithm " * 30
        assert manager.submit(cache_key(long, "fp", 4), long, {}, Tag(1, "old", "rev"))
        wait_until(lambda: manager.status()["state"] == "busy")
        manager.switch_model(PILOT)
        assert manager.model_generation == 2 and manager.completed.empty()
        assert not manager.submit(key, "Test", {}, Tag(1, "old", "rev"))
        assert manager.status()["pid"] is None
        assert manager.submit(key, "Check [T0].", {"[T0]": "GPU"}, Tag(2, "new", "r"))
        assert manager.completed.get(timeout=10).tags == {Tag(2, "new", "r")}
        assert manager.unload()["rssMiB"] == 0
    finally:
        manager.close()
