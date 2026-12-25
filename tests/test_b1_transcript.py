import hashlib
import json
import os
import time

import pytest

from cot_translator.transcript import ConversationTracker, TranscriptReader


def logs(root, cid="main"):
    folder = root / cid / ".system_generated" / "logs"
    folder.mkdir(parents=True)
    return folder


def line(text, **extra):
    data = dict(thinking=text, step_index=2, status="DONE", type="PLANNER_RESPONSE",
                source="MODEL", model="test", created_at="2026-01-01")
    data.update(extra)
    return json.dumps(data, ensure_ascii=False).encode() + b"\n"


def test_physical_tail_partial_rewrite_replacement_and_duplicate_steps(work_dir):
    path = logs(work_dir) / "transcript.jsonl"
    reader = TranscriptReader(work_dir, "main")
    first, second = line("Initial"), line("晚到行🙂", status="CANCELED")
    path.write_bytes(first + second[:-2])
    assert reader.file_size() == len(first + second) - 2
    initial, = reader.poll()
    assert initial.source_end_offset == len(first)
    assert initial.id == hashlib.sha256(b"main|2|2026-01-01|PLANNER_RESPONSE|MODEL|0").hexdigest()[:24]
    assert reader.tail.committed_offset == len(first)
    assert reader.poll() == []
    with path.open("ab") as stream:
        stream.write(second[-2:])
    another, = reader.poll()
    assert another.source_end_offset == reader.file_size() == len(first + second)
    assert initial.id != another.id and another.status == "CANCELED"
    assert reader.tail.line_count == 2
    path.write_bytes(line("Changed") + second)
    changed, repeated = reader.poll()
    assert reader.tail.generation == 1 and changed.id == initial.id and changed.rev != initial.rev
    assert repeated.id == another.id
    replacement = path.with_suffix(".new")
    replacement.write_bytes(path.read_bytes())
    os.replace(replacement, path)
    assert len(reader.poll()) == 2 and reader.tail.generation == 2
    path.write_bytes(b"")
    assert reader.poll() == [] and not reader.blocks and reader.tail.generation == 3


def test_line_budget_and_pre_offset_rewrite(work_dir):
    path = logs(work_dir) / "transcript_full.jsonl"
    path.write_bytes(line("Start") * 20)
    reader = TranscriptReader(work_dir, "main")
    assert len(reader.poll(limit=10)) == 10 and reader.has_more
    assert len(reader.poll(limit=10)) == 10 and not reader.has_more
    path.write_bytes(line("Start") * 19 + line("Alter") + line("End"))
    assert len(reader.poll()) == 21 and reader.tail.generation == 1


def test_lagged_sparse_full_correlation_and_neighbor_drift(work_dir):
    folder = logs(work_dir)
    compact = folder / "transcript.jsonl"
    full = folder / "transcript_full.jsonl"
    padding = b"{}\n" * 129
    compact.write_bytes(padding + line("abc\n<truncated 4 bytes>\nxyz", truncated_fields=["thinking"]))
    full.write_bytes(padding + line("abcBADxyz", step_index=9) + line("abcWRONG"))
    reader = TranscriptReader(work_dir, "main")
    pending, = reader.poll()
    old_revision = pending.rev
    original_offset = pending.source_end_offset
    assert pending.pending_full and pending.truncated and reader.poll() == []
    with full.open("ab") as stream:
        stream.write(line("abcGOODxyz"))
    with compact.open("ab") as stream:
        stream.write(line("Later", step_index=3))
    later, block = reader.poll()
    assert block.source_end_offset == original_offset < later.source_end_offset
    assert not block.truncated and not block.pending_full
    assert block.en == "abcGOODxyz" and block.rev != old_revision
    assert block.rev == hashlib.sha256(b"abcGOODxyz").hexdigest()[:24]
    assert len(reader.blocks) == 2
    assert reader._full.offsets[128] == 128 * 3


@pytest.mark.parametrize("kind", ["transcript", "transcript_full"])
def test_chunks_are_continuous_multibyte_binary_stream(work_dir, kind):
    chunks = logs(work_dir) / "chunks" / kind
    chunks.mkdir(parents=True)
    payload = line("hello中文🙂") + line("second")
    split = payload.index("中".encode()) + 1
    (chunks / "00000000.jsonl").write_bytes(payload[:split])
    (chunks / "00000002.jsonl").write_bytes(payload[split + 8:])
    reader = TranscriptReader(work_dir, "main")
    assert reader.poll() == [] and not reader.tail.committed_offset
    (chunks / "00000001.jsonl").write_bytes(payload[split:split + 8])
    assert reader.file_size() == len(payload)
    assert [block.en for block in reader.poll()] == ["hello中文🙂", "second"]
    assert reader.tail.committed_offset == len(payload)
    assert reader.poll() == []


def test_offline_title_subagents_and_debounce(work_dir, monkeypatch):
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    for cid in ("parent", "child", "other", "tempmediaStorage"):
        folder = logs(work_dir, cid)
        path = folder / "transcript.jsonl"
        path.write_bytes(b'{"type":"USER_INPUT","content":"<USER_REQUEST>  Fix   bug  </USER_REQUEST>"}\n' + line(cid))
        ts = {"child": 300, "parent": 200}.get(cid, 100)
        os.utime(path, (ts, ts))
    agents = work_dir / "parent" / ".system_generated" / "subagents"
    agents.mkdir()
    (agents / "x.json").write_text('{"conversationId":"child"}')
    (agents / "broken.json").write_text("]")
    tracker = ConversationTracker(work_dir)
    rows = tracker.scan()
    assert set(rows) == {"parent", "child", "other"}
    assert rows["child"].is_subagent and tracker.suggest() == "parent"
    assert rows["parent"].describe()["title"] == "Fix bug"
    assert rows["parent"].describe()["thinkingCount"] == 1
    rows["child"].run_state = "RUN_STATE_RUNNING"
    assert tracker.latest_top() == "parent" and tracker.active_other("parent") is None
    rows["other"].run_state = "RUN_STATE_RUNNING"
    assert tracker.latest_top() == "other"
    assert tracker.active_other("parent") == {"cid": "other", "title": "Fix bug", "runState": "RUN_STATE_RUNNING"}
    assert tracker.active_other("other") is None
    assert tracker.suggest() == "parent"
    tracker.candidate_since = time.monotonic() - 2
    assert tracker.suggest() == "other"
    assert tracker.suggest(pin="child", focus="parent") == "child"
    assert tracker.suggest(focus="parent") == "parent"


def test_active_other_uses_recent_newer_mtime_only_when_service_is_offline(work_dir, monkeypatch):
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    now = int(time.time())
    for cid, age in (("a", 180), ("b", 10), ("old", 90)):
        path = logs(work_dir, cid) / "transcript.jsonl"
        path.write_bytes(line(cid))
        os.utime(path, (now - age, now - age))
    tracker = ConversationTracker(work_dir)
    assert tracker.active_other("a") == {"cid": "b", "title": "b", "runState": ""}
    assert tracker.active_other("b") is None
    assert tracker.active_other("a")["cid"] == "b"
    monkeypatch.setattr(tracker.service, "get", lambda: {})
    tracker.scan(force=True)
    assert tracker.active_other("a") is None
    monkeypatch.setattr(tracker.service, "get", lambda: None)
    monkeypatch.setattr(time, "time_ns", lambda: (now + 51) * 1_000_000_000)
    tracker.scan(force=True)
    assert tracker.active_other("a") is None


def test_running_suggestions_are_distinct_and_do_not_change_the_top_conversation(work_dir, monkeypatch):
    for cid, ts in (("a", 300), ("b", 200), ("c", 100)):
        path = logs(work_dir, cid) / "transcript.jsonl"
        path.write_bytes(line(cid))
        os.utime(path, (ts, ts))
    tracker = ConversationTracker(work_dir)
    monkeypatch.setattr(tracker.service, "get", lambda: {
        "a": {"runState": "RUN_STATE_IDLE"},
        "b": {"runState": "RUN_STATE_RUNNING", "title": "First"},
        "c": {"runState": "RUN_STATE_RUNNING", "title": "Second"},
    })
    assert tracker.latest_top() == "b"
    assert tracker.active_other("b") == {"cid": "c", "title": "Second", "runState": "RUN_STATE_RUNNING"}
    assert tracker.active_other("c") == {"cid": "b", "title": "First", "runState": "RUN_STATE_RUNNING"}
    assert tracker.latest_top() == "b"


@pytest.mark.parametrize("metadata", [
    pytest.param({"annotations": {"title": "Running"},
                  "state": {"summary": "summary", "runState": "RUN_STATE_RUNNING"}},
                 id="antigravity-nested"),
    pytest.param({"title": "Running", "summary": "summary", "runState": "RUN_STATE_RUNNING"},
                 id="flat-fallback"),
])
def test_optional_service_enrichment_ttl_and_silent_failure(work_dir, monkeypatch, metadata):
    import http.client

    (logs(work_dir) / "transcript.jsonl").write_bytes(line("test"))
    monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", "localhost:1")
    monkeypatch.setenv("ANTIGRAVITY_CSRF_TOKEN", "test-token")
    calls = []

    class Connection:
        def __init__(self, address, timeout):
            assert timeout == 0.4 and address == "localhost:1"

        def request(self, method, path, body, headers):
            assert method == "POST" and path == "/product.v1.ConversationService/ListConversations"
            assert body == b'{"pageSize":100}'
            assert headers["x-antigravity-csrf-token"] == "test-token"
            assert "X-Codeium-Csrf-Token" not in headers
            calls.append(path)
            if len(calls) > 1:
                raise TimeoutError()

        def getresponse(self):
            return self

        status = 200

        def read(self, size):
            return json.dumps({"conversations": [{"conversationId": "main", **metadata}]}).encode()

        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    tracker = ConversationTracker(work_dir)
    row = tracker.scan()["main"]
    assert row.title == "Running" and row.summary == "summary"
    assert tracker.scan(force=True)["main"].run_state == "RUN_STATE_RUNNING"
    assert len(calls) == 1
    tracker.service.expires = 0
    assert tracker.scan(force=True)["main"].run_state == "" and len(calls) == 2
