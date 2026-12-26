import importlib.util
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from cot_translator.cache import SegmentCache, cache_key
from cot_translator.mcp_server import MIME, PROTOCOLS, URI, App, Transport
from cot_translator.model_registry import REQUIRED_FILES
from cot_translator.win32_native import ProcessHandle
from cot_translator.worker_manager import Completion

PILOT = Path("models/pilot_lr2e5/opus-mt-en-zh-cot-ct2-int8")
real = pytest.mark.skipif(
    not (PILOT / "model.bin").exists() or not all(
        importlib.util.find_spec(name) for name in ("ctranslate2", "sentencepiece")
    ), reason="local CT2 pilot required",
)


def request(method, params=None, rid=1):
    return {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}


def event(text, step=1, **fields):
    return json.dumps({"step_index": step, "status": "DONE", "thinking": text,
                       "type": "PLANNER_RESPONSE", "source": "MODEL", "created_at": "now",
                       **fields}).encode() + b"\n"


def ref(block):
    return {"id": block["id"], "rev": block["rev"]}


def append(path, *records):
    with path.open("ab") as stream:
        stream.writelines(records)


class Client:
    def __init__(self, root, models=Path("models")):
        self.html = root / "panel.html"
        env = dict(os.environ, PYTHONPATH=str(Path("src").resolve()), COT_APP_HTML=str(self.html))
        for name in ("COT_MODEL_DIR", "ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN"):
            env.pop(name, None)
        self.proc = subprocess.Popen(
            [sys.executable, "-B", "-u", "-X", "utf8", "-m", "cot_translator.mcp_server",
             "--data-dir", str(root / "data"), "--brain-dir", str(root / "brain"),
             "--models-dir", str(models), "--html", str(root / "lower-priority.html")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
        )
        self.responses = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        for raw in iter(self.proc.stdout.readline, b""):
            self.responses.put(raw)
        self.responses.put(None)

    def send(self, message):
        self.proc.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b"\r\n")
        self.proc.stdin.flush()

    def receive(self):
        raw = self.responses.get(timeout=10)
        assert raw and raw.endswith(b"\n")
        self.size = len(raw)
        return json.loads(raw)

    def rpc(self, method, **params):
        self.send(request(method, params))
        reply = self.receive()
        assert reply["id"] == 1 and reply["jsonrpc"] == "2.0" and "error" not in reply, reply
        return reply["result"]

    def call(self, name, **args):
        result = self.rpc("tools/call", name=name, arguments=args)
        assert result["content"][0]["type"] == "text"
        return result["structuredContent"]

    def poll(self, cursor=None, **params):
        if cursor:
            params.update(cursor=cursor)
        return self.call("cot_poll", viewId="panel", **params)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.proc.stdin.close()
        try:
            assert self.proc.wait(timeout=8) == 0
            assert self.proc.stderr.read() == b""
        finally:
            self.proc.kill()
            self.proc.wait()
            self.proc.stdout.close()
            self.proc.stderr.close()


@pytest.fixture
def transcript(work_dir):
    logs = work_dir / "brain" / "sample" / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    path = logs / "transcript.jsonl"
    path.write_bytes(b'{"type":"USER_INPUT","content":"private title"}\n' + event("Check CPU."))
    return path


@pytest.fixture
def app(work_dir, monkeypatch):
    for name in ("COT_MODEL_DIR", "ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    model = work_dir / "models" / "pilot_lr2e5"
    model.mkdir(parents=True)
    for name in REQUIRED_FILES:
        (model / name).write_bytes(b"fixture")
    instance = App(SimpleNamespace(html=None, data_dir=work_dir / "data", models_dir=model.parent,
                                   brain_dir=work_dir / "brain", intra_threads=4))

    def submit(key, masked, mapping, tag, *, priority, order_key):
        result = {"masked_zh": "已翻译。" + "".join(mapping), "beam_used": key.beam_mode,
                  "fallbacks": 0, "ms": 1}
        instance.manager.completed.put(Completion(key, {tag}, result))
        return True

    monkeypatch.setattr(instance.manager, "submit", submit)
    try:
        yield instance
    finally:
        instance.close()


@pytest.fixture
def other_tab(app, transcript, monkeypatch):
    path = app.tracker.brain_dir / "other" / ".system_generated" / "logs" / "transcript.jsonl"
    path.parent.mkdir(parents=True)
    path.write_bytes(event("Other tab."))
    os.utime(path, (100, 100))
    app.settings["autoTranslate"] = False
    metadata = {"annotations": {"title": "Other tab"}, "state": {"runState": "RUN_STATE_IDLE"}}
    monkeypatch.setattr(app.tracker.service, "get", lambda: {"other": metadata})

    def start():
        metadata["state"]["runState"] = "RUN_STATE_RUNNING"
        with path.open("ab") as stream:
            stream.write(event("New thinking in the other tab.", step=2))
        app.tracker.scan(force=True)

    return start


def test_concurrent_views_stay_locked_when_another_tab_starts_writing(app, other_tab):
    def poll(view, **args):
        return app.call({"name": "cot_poll", "arguments": {"viewId": view, **args}})["structuredContent"]

    a = poll("viewA", cid="sample", follow=False)
    b = poll("viewB", cid="other", follow=False)
    assert a["settings"]["autoFollow"] is False and a["suggestedActive"] is None
    assert [block["en"] for block in a["changes"]] == ["Check CPU."]
    assert [block["en"] for block in b["changes"]] == ["Other tab."]
    other_tab()
    b = poll("viewB", cursor=b["cursor"])
    assert b["cid"] == "other" and b["suggestedActive"] is None
    assert [block["en"] for block in b["changes"]] == ["New thinking in the other tab."]
    for options in ({}, {"follow": False}, {"cid": "sample", "follow": True}):
        a = poll("viewA", cursor=a["cursor"], **options)
        assert a["cid"] == "sample" and not a["reset"] and not a["changes"]
        assert a["suggestedActive"] == {"cid": "other", "title": "Other tab", "runState": "RUN_STATE_RUNNING"}


def test_open_in_second_tab_does_not_retarget_first_unbound_view(app, other_tab):
    first = app.poll({"viewId": "viewA"})
    assert first["cid"] == "sample"
    explicit = app.call({"name": "open_cot_translator", "arguments": {"conversation_id": "other"}})
    opened = explicit["structuredContent"]
    assert opened["bound"] is True and opened["cid"] == opened["suggestedCid"] == "other"
    assert app.conversations({})["suggestedCid"] == "sample"
    assert app.poll({"viewId": "viewA"})["cid"] == "sample"
    other_tab()
    opened = app.call({"name": "open_cot_translator", "arguments": {}})["structuredContent"]
    assert opened["bound"] is False and opened["cid"] == opened["suggestedCid"] == "other"
    assert app.poll({"viewId": "viewB"})["cid"] == "other"
    assert app.poll({"viewId": "viewA", "cursor": first["cursor"]})["cid"] == "sample"


@pytest.mark.parametrize("meta", [
    {"com.google.antigravity/conversationId": " other ", "conversationId": "sample"},
    {"conversationId": "other", "sessionId": "sample"},
    {"sessionId": "other"},
    {"com.google.antigravity": {"conversationId": "other", "sessionId": "sample"}},
    {"com.google.antigravity": {"sessionId": "other"}},
    {"com.google.antigravity/conversationId": 42, "conversationId": " ", "sessionId": "x" * 257,
     "com.google.antigravity": {"conversationId": [], "sessionId": " other "}},
])
def test_open_and_poll_use_meta_conversation_id(app, other_tab, monkeypatch, meta):
    def call(name, **args):
        return app.call({"name": name, "arguments": args, "_meta": meta})["structuredContent"]

    assert app.tracker.latest_top() == "sample"
    monkeypatch.setattr(app.tracker, "latest_top", lambda: pytest.fail("unexpected fallback"))
    opened = call("open_cot_translator")
    assert opened["bound"] is True
    assert opened["cid"] == opened["suggestedCid"] == opened["hostCid"] == "other"
    page = call("cot_poll", viewId="panel")
    assert page["cid"] == page["hostCid"] == "other"
    assert [b["en"] for b in page["changes"]] == ["Other tab."]

    explicit = call("open_cot_translator", conversation_id="sample")
    assert explicit["bound"] is True and explicit["hostCid"] == "other"
    assert explicit["cid"] == explicit["suggestedCid"] == "sample"
    picked = call("cot_poll", viewId="panel", cid="sample")
    assert picked["cid"] == "sample" and picked["hostCid"] == "other"
    assert call("cot_poll", viewId="panel")["cid"] == "sample"
    assert call("cot_poll", viewId="panel", active=False)["hostCid"] == "other"


@pytest.mark.parametrize("meta", [None, [], "bad", {"com.google.antigravity": 1},
                                  {"conversationId": " ", "sessionId": "x" * 257}])
def test_invalid_host_metadata_leaves_open_unbound(app, transcript, meta):
    opened = app.call({"name": "open_cot_translator", "_meta": meta})["structuredContent"]
    assert opened["bound"] is False and opened["hostCid"] is None and opened["cid"] == "sample"


def test_explicit_open_before_first_transcript_waits_for_that_conversation(app, other_tab):
    other_tab()
    opened = app.open({"conversation_id": "new"})
    assert opened["bound"] and opened["cid"] == "new"
    waiting = app.poll({"viewId": "newPanel", "cid": opened["cid"], "follow": False})
    assert waiting["cid"] == "new" and waiting["changes"] == []
    assert waiting["suggestedActive"]["cid"] == "other"
    path = app.tracker.brain_dir / "new" / ".system_generated" / "logs" / "transcript.jsonl"
    path.parent.mkdir(parents=True)
    path.write_bytes(event("First thought."))
    app.tracker.scan(force=True)
    ready = app.poll({"viewId": "newPanel", "cursor": waiting["cursor"]})
    assert ready["cid"] == "new"
    assert [block["en"] for block in ready["changes"]] == ["First thought."]


def test_waiting_panel_translates_first_thought_written_after_binding(app):
    app.poll({"viewId": "a", "cid": "new"})
    assert app.views["a"].baseline_offset == 0
    path = app.tracker.brain_dir / "new" / ".system_generated" / "logs" / "transcript.jsonl"
    path.parent.mkdir(parents=True)
    path.write_bytes(event("First thought."))
    app.tracker.scan(force=True)
    block, = app.poll({"viewId": "a"})["changes"]
    assert app.translations[block["id"]].origin == "live"


def test_open_seeds_only_the_newest_of_100_and_reopens_from_cache_read_only(app, transcript, monkeypatch):
    transcript.write_bytes(b"".join(event(f"History {i}.", i) for i in range(1, 100))
                           + event("Newest thought.", 100))
    args = {"viewId": "a", "limit": 100}
    page = app.poll(args)
    rows = page["changes"]
    assert [b["step"] for b in rows] == list(range(1, 101))
    assert [b["state"] for b in rows] == ["idle"] * 99 + ["queued"]
    latest = rows[-1]
    assert list(app.translations) == [latest["id"]]
    assert app.translations[latest["id"]].origin == "live"
    assert app.manager.completed.qsize() == 1
    app.tick()
    assert app.cache.stats()["cacheRows"] == 1
    app.poll({"viewId": "a", "active": False})
    app._drop(latest["id"])  # Force the next view to hydrate from SQLite.
    app.cache.db.execute("PRAGMA query_only=ON")
    monkeypatch.setattr(app, "_start", lambda *a, **kw: pytest.fail("cached card dispatched"))
    reopened = app.poll({"viewId": "reopened", "limit": 100})
    assert [b["state"] for b in reopened["changes"]] == ["idle"] * 99 + ["done"]
    assert reopened["changes"][-1]["zh"] == "已翻译。"
    assert not app.translations and app.manager.completed.empty()
    assert reopened["worker"]["pid"] is None and reopened["worker"]["queued"] == 0


def test_manual_open_and_refined_latest_never_dispatch(app, transcript, monkeypatch):
    transcript.write_bytes(event("Older.") + event("Newest.", 2))
    app.update_settings({"patch": {"autoTranslate": False}})
    page = app.poll({"viewId": "a"})
    assert [b["state"] for b in page["changes"]] == ["idle", "idle"]
    assert not app.translations and app.manager.completed.empty()
    latest = page["changes"][-1]
    app.save_refined({"cid": "sample", "block_id": latest["id"], "rev": latest["rev"], "zh": "精翻"})
    app.update_settings({"patch": {"autoTranslate": True}})
    app.cache.db.execute("PRAGMA query_only=ON")
    monkeypatch.setattr(app, "_start", lambda *a, **kw: pytest.fail("refined card dispatched"))
    page = app.poll({"viewId": "a"})
    assert [b["state"] for b in page["changes"]] == ["idle", "refined"]
    assert page["worker"]["pid"] is None and app.manager.completed.empty()


def test_return_to_bottom_clears_browse_but_keeps_the_latest_live_translation(app, transcript):
    transcript.write_bytes(event("Older.", 285) + event("Newest.", 287))
    first = app.poll({"viewId": "a"})
    older, newest = first["changes"]
    seed = app.translations[newest["id"]]
    browsing = app.poll({"viewId": "a", "cursor": first["cursor"], "browse": [ref(newest), ref(older)]})
    assert app.translations[older["id"]].origin == "browse"
    bottom = app.poll({"viewId": "a", "cursor": browsing["cursor"]})
    assert list(app.translations) == [newest["id"]]
    assert app.translations[newest["id"]] is seed and seed.origin == "live"
    app.tick()
    done = app.poll({"viewId": "a", "cursor": bottom["cursor"]})
    assert [(b["step"], b["state"]) for b in done["changes"]] == [(287, "done")]
    assert app.cache.stats()["cacheRows"] == 1


def test_in_progress_latest_waits_for_completion_without_seeding_older_done(app, transcript):
    history = b"".join(event(f"History {i}.", i) for i in range(1, 100))
    transcript.write_bytes(history + event("Working.", 100, status="IN_PROGRESS"))
    args = {"viewId": "a", "limit": 100}
    page = app.poll(args)
    assert [b["state"] for b in page["changes"]] == ["idle"] * 100
    assert not app.translations and app.manager.completed.empty()
    transcript.write_bytes(history + event("Finished.", 100))
    done = app.poll(args)["changes"]
    assert [b["state"] for b in done] == ["idle"] * 99 + ["queued"]
    assert list(app.translations) == [done[-1]["id"]] and app.manager.completed.qsize() == 1


def test_catch_up_and_before_defer_the_single_seed_until_live_poll(app, transcript):
    transcript.write_bytes(b"".join(event(f"History {i}.", i) for i in range(1, 100))
                           + b"{}\n" * 930 + event("Newest thought.", 100))
    args = {"viewId": "a", "limit": 1}
    first = app.poll(args)
    assert first["catchingUp"] and first["changes"][0]["step"] == 99
    middle = app.poll(dict(args, cursor=first["cursor"], browse=[ref(first["changes"][0])]))
    assert middle["catchingUp"] and not app.translations and app.manager.completed.empty()
    older = app.poll(dict(args, cursor=middle["cursor"], before=first["before"]))
    assert not older["catchingUp"] and older["changes"][0]["step"] == 98
    assert app.views["a"].seed_latest and not app.translations and app.manager.completed.empty()
    live = app.poll(dict(args, cursor=older["cursor"]))
    latest, = live["changes"]
    assert latest["step"] == 100 and latest["state"] == "queued"
    assert list(app.translations) == [latest["id"]] and app.manager.completed.qsize() == 1
    assert not app.views["a"].seed_latest
    app.poll(dict(args, cursor=live["cursor"], before=live["before"]))
    assert app.manager.completed.qsize() == 1


def test_initial_catch_up_retains_activation_boundary_and_submits_newest_first(app, transcript):
    transcript.write_bytes(b"".join(event(f"History {i}.", i) for i in range(1030)))
    first = app.poll({"viewId": "a", "limit": 1})
    boundary = transcript.stat().st_size
    assert app.views["a"].baseline_offset == boundary
    assert first["catchingUp"] and not app.translations
    append(transcript, event("Newer.", 1100), event("Newest.", 1101))
    middle = app.poll({"viewId": "a", "cursor": first["cursor"]})
    assert middle["catchingUp"] and not app.translations
    last = app.poll({"viewId": "a", "cursor": middle["cursor"], "limit": 1})
    assert not last["catchingUp"] and last["changes"][0]["step"] == 1101
    blocks = app.readers["sample"].blocks
    assert [blocks[i].step_index for i in app.translations] == [1101, 1100]
    assert app.manager.completed.qsize() == 2
    assert app.views["a"].baseline_offset == boundary
    assert all(t.origin == "live" for t in app.translations.values())


def test_only_seeded_and_new_truncated_cards_resolve_live(app, transcript):
    transcript.write_bytes(event("Check...today.", truncated_fields=["thinking"])
                           + event("Seed...this.", 2, truncated_fields=["thinking"]))
    first = app.poll({"viewId": "a"})
    assert list(app.views["a"].deferred_live) == [first["changes"][-1]["id"]]
    append(transcript, event("Review...now.", 3, truncated_fields=["thinking"]))
    second = app.poll({"viewId": "a", "cursor": first["cursor"]})
    assert not app.translations and second["changes"][0]["pendingFull"]
    transcript.with_name("transcript_full.jsonl").write_bytes(
        event("Check the code today.") + event("Seed only this.", 2) + event("Review the changes now.", 3))
    page = app.poll({"viewId": "a", "cursor": second["cursor"]})
    old, seeded, new = page["changes"]
    assert old["state"] == "idle" and not old["truncated"]
    assert new["state"] == seeded["state"] == "queued"
    assert list(app.translations) == [new["id"], seeded["id"]]


def test_rewrite_rebases_except_for_observed_in_progress_events(app, transcript):
    transcript.write_bytes(b"".join(event("Thinking.", i, status="IN_PROGRESS") for i in range(40)))
    app.poll({"viewId": "a"})
    assert len(app.views["a"].in_progress_watch) == 32
    transcript.write_bytes(event("Unrelated.", 41) + event("Finished.", 39) + event("Old.", 1))
    page = app.poll({"viewId": "a"})
    changes = {b["step"]: b["state"] for b in page["changes"] if b["op"] == "upsert"}
    assert page["reset"] and changes == {41: "idle", 39: "queued", 1: "idle"}
    transcript.write_bytes(event("Replacement.", 42))
    app.poll({"viewId": "a"})
    assert not app.translations


@pytest.mark.parametrize("change", ["hidden", "expired", "toggle", "beam", "model", "switch"])
def test_reactivation_or_decoder_change_seeds_only_latest_and_resumes_live(app, transcript, change):
    args = {"viewId": "a", "cid": "sample"}
    first = app.poll(args)
    assert first["changes"][0]["state"] == "queued" and len(app.translations) == 1
    if change == "hidden":
        app.poll({"viewId": "a", "active": False})
    elif change == "expired":
        app.views["a"].touched -= 11
    elif change == "toggle":
        app.update_settings({"patch": {"autoTranslate": False}})
    elif change == "switch":
        app.poll({"viewId": "a", "cid": "another"})
    append(transcript, event("During break.", 2), event("Newest during break.", 3))
    patches = {"toggle": {"autoTranslate": True}, "beam": {"beamMode": 4},
               "model": {"modelSelection": "pilot_lr2e5"}}
    if change in patches:
        app.update_settings({"patch": patches[change]})
    resumed = app.poll(args)
    assert [b["state"] for b in resumed["changes"]] == ["idle", "idle", "queued"]
    assert list(app.translations) == [resumed["changes"][-1]["id"]]
    app.tick()
    assert app.cache.stats()["cacheRows"] == 1
    append(transcript, event("After resuming.", 4))
    page = app.poll(args)
    assert [b["state"] for b in page["changes"]] == ["idle", "idle", "done", "queued"]


def test_switch_cancels_previous_seed_and_queues_only_new_conversation_latest(app, other_tab):
    app.settings["autoTranslate"] = True
    first = app.poll({"viewId": "a", "cid": "sample"})
    assert first["changes"][0]["state"] == "queued"
    other_tab()
    second = app.poll({"viewId": "a", "cid": "other"})
    assert [b["state"] for b in second["changes"]] == ["idle", "queued"]
    assert list(app.translations) == [second["changes"][-1]["id"]]
    app.tick()
    assert app.cache.stats()["cacheRows"] == 1


def test_inactive_poll_is_lightweight_and_rejects_unknown_hidden_or_wrong_view(app, transcript, monkeypatch):
    app.settings["autoTranslate"] = False
    block, = app.poll({"viewId": "a"})["changes"]
    args = {"cid": "sample", "blocks": [ref(block)]}
    monkeypatch.setattr(app.tracker, "scan", lambda **kwargs: pytest.fail("scanned transcript"))
    assert app.translate(dict(args, viewId="unknown"))["stale"] == 1
    assert app.translate(dict(args, cid="other", viewId="a"))["stale"] == 1
    assert not app.poll({"viewId": "a", "active": False})["active"]
    assert app.translate(dict(args, viewId="a"))["stale"] == 1
    assert app.manager.completed.empty()


def test_last_watcher_cancels_all_origins_and_auto_off_keeps_explicit(app, transcript):
    transcript.write_bytes(event("Manual.") + event("Browse.", 2) + event("Live.", 3))
    manual, old, _ = app.poll({"viewId": "a"})["changes"]
    app.poll({"viewId": "b"})
    app.poll({"viewId": "a", "browse": [ref(old)]})
    app.translate({"viewId": "a", "cid": "sample", "blocks": [ref(manual)]})
    assert {t.origin for t in app.translations.values()} == {"explicit", "browse", "live"}
    app.poll({"viewId": "b", "browse": [ref(old)]})
    app.poll({"viewId": "a", "cid": "other"})
    assert all(t.view_ids == {"b"} for t in app.translations.values())
    app.update_settings({"patch": {"autoTranslate": False}})
    assert list(app.translations) == [manual["id"]]
    app.poll({"viewId": "b", "active": False})
    app.tick()
    assert not app.translations and app.cache.stats()["cacheRows"] == 0


@pytest.mark.parametrize("end", ["switch", "hidden", "tick", "poll"])
def test_last_view_switch_hide_or_expiry_drops_all_work_before_completions(app, transcript, end):
    transcript.write_bytes(event("Manual.") + event("Browsing.", 2) + event("New.", 3))
    first, second, newest = app.poll({"viewId": "a"})["changes"]
    app.poll({"viewId": "a", "browse": [ref(second)]})
    app.translate({"viewId": "a", "cid": "sample", "blocks": [ref(first)]})
    assert len(app.translations) == 3
    original = app.translations[newest["id"]].tag
    if end == "switch":
        app.poll({"viewId": "a", "cid": "other"})
    elif end == "hidden":
        app.poll({"viewId": "a", "active": False})
    else:
        app.views["a"].touched -= 11
        if end == "poll":
            app.poll({"viewId": "a"})
            assert list(app.translations) == [newest["id"]]
            assert app.translations[newest["id"]].tag != original
    app.tick()
    if end == "poll":
        assert app.translations[newest["id"]].state == "done" and app.cache.stats()["cacheRows"] == 1
    else:
        assert not app.translations and app.cache.stats()["cacheRows"] == 0


def test_browse_is_a_union_of_active_snapshots_and_promotion_survives_scrolling(app, transcript):
    append(transcript, event("Thinking.", 2, status="IN_PROGRESS"))
    block, _ = app.poll({"viewId": "a"})["changes"]
    for view in ("a", "b"):
        app.poll({"viewId": view, "browse": [ref(block)]})
    item = app.translations[block["id"]]
    assert item.origin == "browse" and item.view_ids == {"a", "b"}
    app.poll({"viewId": "a", "browse": []})
    assert item.view_ids == {"b"}
    app.poll({"viewId": "b"})
    assert not app.translations
    old = app.manager.completed.get_nowait()
    app.poll({"viewId": "a", "browse": [ref(block)]})
    new = app.manager.completed.get_nowait()
    assert next(iter(new.tags)).incarnation > next(iter(old.tags)).incarnation
    app.manager.completed.put(old)
    app.tick()
    item = app.translations[block["id"]]
    assert item.state == "queued" and not app.cache.stats()["cacheRows"]
    app.translate({"viewId": "a", "cid": "sample", "blocks": [ref(block)]})
    app.poll({"viewId": "a"})
    assert item.origin == "explicit" and block["id"] in app.translations
    app.manager.completed.put(new)
    app.tick()
    assert item.state == "done"


def test_browse_schema_and_server_reject_unstable_stale_and_refined_blocks(app, transcript):
    transcript.write_bytes(event("Old.") + event("Failed.", 2, status="ERROR")
                           + event("Stopped.", 3, status="CANCELED") + event("Partial.", 4, truncated_fields=["thinking"])
                           + event("Manual.", 5) + event("Thinking.", 6, status="IN_PROGRESS"))
    rows = app.poll({"viewId": "a"})["changes"]
    manual = rows[4]
    app.save_refined({"cid": "sample", "block_id": manual["id"], "rev": manual["rev"], "zh": "改"})
    args = {"viewId": "a", "active": True, "browse": [ref(b) for b in rows]}
    args["browse"][0]["rev"] = "wrong"
    app.call({"name": "cot_poll", "arguments": args})
    assert not app.translations
    for bad in ({"active": 0}, {"browse": [ref(manual)] * 7}, {"browse": [{"id": manual["id"]}]}):
        with pytest.raises(ValueError):
            app.call({"name": "cot_poll", "arguments": {**args, **bad}})
    app.call({"name": "cot_poll", "arguments": {"viewId": "a", "browse": []}})


def test_follow_debounce_is_independent_per_view(app, other_tab, monkeypatch):
    now = 100.0
    monkeypatch.setattr("cot_translator.mcp_server.time", SimpleNamespace(monotonic=lambda: now))
    for view_id in ("viewA", "viewB", "viewC"):
        assert app.poll({"viewId": view_id})["cid"] == "sample"
    other_tab()
    follow_b = {"viewId": "viewB", "follow": True}
    follow_c = {"viewId": "viewC", "follow": True}
    assert app.poll(follow_b)["cid"] == "sample"
    now = 101.0
    assert app.poll(follow_c)["cid"] == "sample"
    assert app.poll({"viewId": "viewA", "cid": "sample"})["cid"] == "sample"
    now = 101.49
    assert app.poll(follow_b)["cid"] == "sample"
    now = 101.5
    switched = app.poll(follow_b)
    assert switched["cid"] == "other" and switched["reset"]
    assert [block["step"] for block in switched["changes"]] == [1, 2]
    assert app.poll(follow_c)["cid"] == "sample"
    assert app.poll({"viewId": "viewA"})["cid"] == "sample"
    now = 102.5
    assert app.poll(follow_c)["cid"] == "other"
    assert app.poll({"viewId": "viewB"})["cid"] == "other"
    assert app.poll({"viewId": "viewA"})["cid"] == "sample"


def test_explicit_cid_and_follow_false_cancel_pending_global_follow(app, other_tab, monkeypatch):
    now = 100.0
    monkeypatch.setattr("cot_translator.mcp_server.time", SimpleNamespace(monotonic=lambda: now))
    app.settings["autoFollow"] = True
    poll = {"viewId": "panel"}
    assert app.poll(poll)["cid"] == "sample"
    other_tab()
    for override in ({"follow": False}, {"cid": "sample", "follow": True}):
        assert app.poll(poll)["cid"] == "sample"
        now += 2
        assert app.poll({**poll, **override})["cid"] == "sample"
    assert app.poll(poll)["cid"] == "sample"
    now += 2
    assert app.poll(poll)["cid"] == "other"


@pytest.mark.parametrize("status", ["ERROR", "CANCELED"])
def test_only_manual_translation_for_unsuccessful_blocks_and_no_cache(app, transcript, status):
    transcript.write_bytes(event("Older.") + event("Review the changes.", 2, status=status))
    first = app.poll({"viewId": "panel"})
    older, block = first["changes"]
    assert older["state"] == block["state"] == "idle" and app.manager.completed.empty()
    args = {"viewId": "panel", "cid": "sample", "blocks": [{"id": block["id"], "rev": block["rev"]}]}
    result = app.call({"name": "cot_translate", "arguments": args})["structuredContent"]
    assert result["accepted"] == 1
    app.tick()
    page = app.poll({"viewId": "panel", "cursor": first["cursor"]})
    translated, = page["changes"]
    assert translated["state"] == "done" and translated["zh"] == "已翻译。"
    assert page["server"]["cacheRows"] == 0


def test_pending_full_requires_force_and_keeps_polling_without_cache(app, transcript):
    transcript.write_bytes(event("Review the changes.", truncated_fields=["thinking"]) +
                           event("Still thinking.", step=2, status="IN_PROGRESS"))
    page = app.poll({"viewId": "panel"})
    assert not page["catchingUp"] and not page["hasOlder"] and page["nextPollMs"] == 200
    assert app.manager.completed.empty()
    args = {"viewId": "panel", "cid": "sample",
            "blocks": [{"id": b["id"], "rev": b["rev"]} for b in page["changes"]]}
    assert app.translate(args)["stale"] == 2
    forced = app.translate(dict(args, force=True))
    assert forced["accepted"] == 1 and forced["stale"] == 1
    app.tick()
    assert app.cache.stats()["cacheRows"] == 0


def test_deduplicated_provisional_waiter_does_not_suppress_stable_cache_entry(app, transcript):
    transcript.write_bytes(event("Review the changes.", status="ERROR") + event("Review the changes.", step=2))
    page = app.poll({"viewId": "panel"})
    failed, done = page["changes"]
    app.translate({"cid": "sample", "viewId": "panel", "blocks": [ref(done), ref(failed)]})
    stable = app.manager.completed.get_nowait()
    provisional = app.manager.completed.get_nowait()
    assert stable.key == provisional.key
    # Process the provisional subscriber first to exercise the order-sensitive path.
    stable.tags = [app.translations[failed["id"]].tag, app.translations[done["id"]].tag]
    app.manager.completed.put(stable)
    app.tick()
    assert app.cache.stats()["cacheRows"] == 1


def test_pagination_anchor_ignores_completion_from_another_page(app, transcript):
    transcript.write_bytes(b"".join(event(f"Translate step {i}.", i) for i in range(1, 4)))
    first = app.poll({"viewId": "panel", "limit": 1})
    assert first["hasOlder"] and first["hasMore"] and not first["catchingUp"]
    assert first["before"] == first["changes"][0]["id"]
    app.translate({"cid": "sample", "viewId": "panel", "blocks": [ref(first["changes"][0])]})
    app.tick()
    second = app.poll({"viewId": "panel", "limit": 1, "cursor": first["cursor"], "before": first["before"]})
    changes = {change["step"]: change for change in second["changes"]}
    assert changes[3]["state"] == "done" and changes[2]["state"] == "idle"
    assert second["before"] == changes[2]["id"] and second["hasOlder"]
    third = app.poll({"viewId": "panel", "limit": 1, "cursor": second["cursor"], "before": second["before"]})
    assert third["changes"][0]["step"] == 1
    assert not third["hasOlder"] and not third["catchingUp"] and not third["hasMore"]


@pytest.mark.parametrize("origin", ["explicit", "browse"])
def test_before_is_read_only_and_off_page_requests_get_live_updates(app, transcript, origin):
    transcript.write_bytes(event("First.") + event("Second.", 2) + event("Third.", 3, status="IN_PROGRESS"))
    args = {"viewId": "a", "limit": 1}
    first = app.poll(args)
    old = app.poll(dict(args, cursor=first["cursor"], before=first["before"]))
    block, = old["changes"]
    demand = [ref(block)]
    assert block["state"] == "idle" and not app.translations
    append(transcript, event("Live.", 4))
    page = app.poll(dict(args, cursor=old["cursor"], before=old["before"], browse=demand))
    assert not app.translations and not page["hasOlder"]
    if origin == "explicit":
        assert app.translate({"viewId": "a", "cid": "sample", "blocks": demand})["accepted"] == 1
    else:
        args["browse"] = demand
    queued = app.poll(dict(args, cursor=page["cursor"]))
    assert {b["step"]: b["state"] for b in queued["changes"]} == {2: "queued", 4: "queued"}
    assert app.translations[block["id"]].origin == origin
    if origin == "browse":
        canceled = app.poll({"viewId": "a", "limit": 1, "cursor": queued["cursor"]})
        assert [(b["step"], b["state"]) for b in canceled["changes"]] == [(2, "idle")]
        queued = app.poll(dict(args, cursor=canceled["cursor"]))
    app.tick()
    done = app.poll(dict(args, cursor=queued["cursor"]))
    assert {b["step"]: b["state"] for b in done["changes"]} == {2: "done", 4: "done"}


def test_hydration_is_batched_read_only_full_and_memoized_across_unchanged_polls(app, transcript, monkeypatch):
    from cot_translator import mcp_server

    transcript.write_bytes(event("Check CPU.\nNext.") + event("Check GPU.", 2) + event("Check CPU.", 3))
    key = cache_key("Check [T0].", app.fp, 2)
    app.cache.put(key, {"masked_zh": "检查 [T0]。", "beam_used": 4})
    calls = []
    real_segment = mcp_server.segment
    real_peek = app.cache.peek_many

    def probe(keys):
        calls.append("peek")
        return real_peek(keys)

    def split(text):
        calls.append("split")
        return real_segment(text)

    monkeypatch.setattr(app.cache, "peek_many", probe)
    monkeypatch.setattr(mcp_server, "segment", split)
    monkeypatch.setattr(app.manager, "submit", lambda *a, **kw: pytest.fail("worker woke up"))
    app.cache.db.execute("PRAGMA query_only=ON")
    page = app.poll({"viewId": "a"})
    partial, gpu, cpu = page["changes"]
    assert (cpu["zh"], gpu["zh"], cpu["beamUsed"]) == ("检查 CPU。", "检查 GPU。", 4)
    assert partial["zh"] is None and not app.translations
    for _ in range(3):
        page = app.poll({"viewId": "a", "cursor": page["cursor"], "browse": [ref(cpu)]})
        assert page["changes"] == []
    assert calls == ["split"] * 3 + ["peek"]
    assert not app.cache.hits and not app.cache.misses
    app.cache.db.execute("PRAGMA query_only=OFF")
    app.cache.put(cache_key("Next.", app.fp, 2), {"masked_zh": "下一项。", "beam_used": 2})
    page = app.poll({"viewId": "a", "cursor": page["cursor"]})
    assert [b["zh"] for b in page["changes"]] == ["检查 CPU。\n下一项。"]
    other = SegmentCache(app.store.path.parent)
    try:
        other.put(key, {"masked_zh": "验证 [T0]。", "beam_used": 2})
    finally:
        other.close()
    page = app.poll({"viewId": "a", "cursor": page["cursor"]})
    assert page["changes"][1]["zh"] == "验证 GPU。"
    assert not app.translations and calls.count("peek") == 3


def test_external_cache_write_invalidates_historical_miss_with_auto_disabled(app, transcript):
    app.settings["autoTranslate"] = False
    page = app.poll({"viewId": "a"})
    assert page["changes"][0]["zh"] is None
    other = SegmentCache(app.store.path.parent)
    try:
        other.put(cache_key("Check [T0].", app.fp, 2), {"masked_zh": "检查 [T0]。", "beam_used": 2})
    finally:
        other.close()
    cached, = app.poll({"viewId": "a", "cursor": page["cursor"]})["changes"]
    assert cached["zh"] == "检查 CPU。" and not app.translations


def test_active_reader_survives_lru_pressure_and_only_inactive_lru_is_evicted(app, transcript):
    for i in range(6):
        path = app.tracker.brain_dir / str(i) / ".system_generated" / "logs" / "transcript.jsonl"
        path.parent.mkdir(parents=True)
        path.write_bytes(event(f"Conversation {i}."))
    for i in range(5):
        app.poll({"viewId": str(i), "cid": str(i)})
    readers = dict(app.readers)
    assert len(readers) == 5
    app.poll({"viewId": "1", "active": False})
    app.poll({"viewId": "5", "cid": "5"})
    assert list(app.readers) == ["0", "2", "3", "4", "5"]
    assert all(app.readers[k] is readers[k] for k in ["0", "2", "3", "4"])


def test_tick_retries_explicit_fifo_live_newest_then_browse_fifo(app, transcript, monkeypatch):
    submitted = []

    def reject(key, masked, mapping, tag, **options):
        submitted.append(tag.block_id)
        return False

    monkeypatch.setattr(app.manager, "submit", reject)
    transcript.write_bytes(b"".join(event(f"Older {i}.", i) for i in range(4)))
    first = app.poll({"viewId": "a"})["changes"]
    append(transcript, event("New.", 4), event("Newest.", 5))
    page = app.poll({"viewId": "a", "browse": [ref(b) for b in first[:2]]})
    app.translate({"viewId": "a", "cid": "sample", "blocks": [ref(b) for b in first[2:]]})
    submitted.clear()
    app.tick()
    assert submitted == [page["changes"][i]["id"] for i in (2, 3, 5, 4, 0, 1)]


def test_live_retry_after_admission_limit_keeps_its_original_order(app, transcript, monkeypatch):
    transcript.write_bytes(event("Thinking.", status="IN_PROGRESS"))
    app.poll({"viewId": "a"})
    append(transcript, *(event(f"Check step {step}.", step) for step in range(2, 59)))
    submitted = []

    def reject(key, masked, mapping, tag, **options):
        submitted.append(app.readers["sample"].blocks[tag.block_id].step_index)
        return False

    monkeypatch.setattr(app.manager, "submit", reject)
    app.poll({"viewId": "a"})
    assert submitted == list(range(58, 2, -1))
    newest = next(iter(app.translations))
    app._drop(newest)
    app.poll({"viewId": "a"})
    assert submitted[-1] == 2
    submitted.clear()
    app.tick()
    assert submitted == list(range(57, 1, -1))


@pytest.mark.parametrize("outcome", ["cancel", "error", "fallback", "newer"])
def test_forced_replacement_preserves_prior_or_newer_refinement(app, transcript, outcome):
    app.settings["autoTranslate"] = False
    block, = app.poll({"viewId": "a"})["changes"]
    args = {"cid": "sample", "block_id": block["id"], "rev": block["rev"], "zh": "用户校正"}
    app.save_refined(args)
    request = {"viewId": "a", "cid": "sample", "blocks": [ref(block)], "force": True}
    assert app.translate(request)["accepted"] == 1
    assert app.cache.get_refined("sample", block["id"], block["rev"])["zh"] == "用户校正"
    if outcome == "cancel":
        app.poll({"viewId": "a", "active": False})
    elif outcome == "newer":
        other = SegmentCache(app.store.path.parent)
        try:
            other.save_refined("sample", block["id"], block["rev"], block["en"], None, "更新", "general")
        finally:
            other.close()
    else:
        result = app.manager.completed.get_nowait()
        result.result.update({"error": "failed"} if outcome == "error" else {"fallbacks": 1})
        app.manager.completed.put(result)
    app.tick()
    card, = app.poll({"viewId": "a"})["changes"]
    assert card["state"] == "refined" and card["zh"] == ("更新" if outcome == "newer" else "用户校正")


def test_model_save_poll_manual_edit_and_force_nmt(app, transcript):
    transcript.write_bytes(event("Review the code."))
    first = app.poll({"viewId": "a"})
    block, = first["changes"]
    request = {"viewId": "a", "cid": "sample", "blocks": [ref(block)]}
    assert app.translate(request)["accepted"] == 1
    app.tick()
    args = dict(cid="sample", block_id=block["id"], rev=block["rev"], zh="检查代码。")
    sequence = app.sequence
    saved = app.call({"name": "cot_save_refined", "arguments": args})["structuredContent"]
    assert saved == {"saved": True, "cid": "sample", "block_id": block["id"], "rev": block["rev"],
                     "sourceTag": "ai-refine", "feedbackCount": 1, "codeSpanWarning": False}
    assert app.sequence == sequence + 1
    row, = app.cache.list_feedback()
    assert row["nmt_zh"] == "已翻译。" and row["domain"] == "swe/debug"
    second = app.poll({"viewId": "a", "cursor": first["cursor"]})
    refined, = second["changes"]
    assert refined["state"] == "refined" and refined["zh"] == args["zh"] and refined["fallbacks"] == 0
    assert refined["refinedBy"] == "ai-refine" and second["server"]["feedbackCount"] == 1
    app.call({"name": "cot_save_refined", "arguments": dict(args, source_tag="manual-edit")})
    manual, = app.poll({"viewId": "a", "cursor": second["cursor"]})["changes"]
    assert manual["refinedBy"] == "manual-edit"
    assert app.translate(request)["results"][0]["state"] == "refined"
    assert app.translate(dict(request, force=True))["accepted"] == 1
    assert app.cache.get_refined("sample", block["id"], block["rev"])["zh"] == args["zh"]
    app.tick()
    assert app.cache.get_refined("sample", block["id"], block["rev"]) is None
    done, = app.poll({"viewId": "a"})["changes"]
    assert done["state"] == "done" and done["zh"] == "已翻译。"
    assert app.cache.feedback_count() == 1


def test_refine_does_not_require_model_and_fence_warning_is_soft(app, transcript):
    app.fp = None
    transcript.write_bytes(event("Review this.\n~~~py\nx = 1\n~~~"))
    block, = app.poll({"viewId": "a"})["changes"]
    args = {"cid": "sample", "block_id": block["id"], "rev": block["rev"],
            "zh": "检查。", "save_for_finetune": False}
    saved = app.call({"name": "cot_save_refined", "arguments": args})["structuredContent"]
    assert saved["codeSpanWarning"] and saved["saved"] and saved["feedbackCount"] == 0
    assert app.poll({"viewId": "b"})["changes"][0]["state"] == "refined"
    assert app.manager.completed.empty()


@pytest.mark.parametrize("bad", [
    {"zh": " \n\t"}, {"zh": ""}, {"zh": "长" * 200001}, {"rev": "old"}, {"cid": "other"},
    {"block_id": "other"}, {"source_tag": "spoof"}, {"save_for_finetune": 1}, {"src_en": "spoof"},
], ids=["blank", "empty", "too-long", "stale", "other-cid", "other-id", "tag", "bool", "extra"])
def test_refine_validation_rejects_spoofed_or_stale_writes(app, transcript, bad):
    block, = app.poll({"viewId": "a"})["changes"]
    args = dict(cid="sample", block_id=block["id"], rev=block["rev"], zh="检查。")
    with pytest.raises(ValueError):
        app.call({"name": "cot_save_refined", "arguments": {**args, **bad}})
    assert app.cache.feedback_count() == 0
    assert app.cache.get_refined("sample", block["id"], block["rev"]) is None


def test_external_refinement_of_older_card_arrives_on_live_poll(app, transcript, work_dir):
    app.settings["autoTranslate"] = False
    transcript.write_bytes(event("First.") + event("Second.", step=2))
    first = app.poll({"viewId": "a", "limit": 2})
    old = first["changes"][0]
    cache = SegmentCache(work_dir / "data")
    try:
        cache.save_refined("sample", old["id"], old["rev"], old["en"], None, "第一项。", "general")
    finally:
        cache.close()
    result = app.poll({"viewId": "a", "limit": 1, "cursor": first["cursor"]})
    change, = result["changes"]
    assert change["id"] == old["id"] and change["state"] == "refined"
    assert result["server"]["feedbackCount"] == 1


def test_refine_helpers_never_appear_in_picker_or_follow_targets(app, transcript, monkeypatch):
    logs = app.tracker.brain_dir / "helper" / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    path = logs / "transcript.jsonl"
    marker = b'{"type":"USER_INPUT","content":"<USER_REQUEST> [COT_REFINE_TASK] translate"}\n'
    path.write_bytes(b"{}\n" + marker + event("Translate."))
    with transcript.open("ab") as stream:
        stream.write(marker)
    monkeypatch.setattr(app.tracker.service, "get", lambda: {
        "helper": {"runState": "RUN_STATE_RUNNING", "title": "External title"},
    })
    for include in (False, True):
        rows = app.tracker.scan(force=True)
        assert rows["helper"].is_subagent and not rows["sample"].is_subagent
        assert app.tracker.latest_top() == "sample" and app.tracker.active_other("sample") is None
        assert [r["cid"] for r in app.conversations({"includeSubagents": include})["conversations"]] == ["sample"]
        assert app.poll({"viewId": "main", "follow": True})["suggestedActive"] is None


def test_catch_up_poll_interval_is_independent_of_older_pages(app, transcript):
    app.settings["autoTranslate"] = False
    transcript.write_bytes(b"{}\n" * 511 + event("First.") + event("Second.", step=2))
    first = app.poll({"viewId": "panel", "limit": 1})
    assert first["catchingUp"] and first["hasMore"] and not first["hasOlder"]
    assert first["nextPollMs"] == 200
    second = app.poll({"viewId": "panel", "cursor": first["cursor"], "limit": 1})
    assert not second["catchingUp"] and second["hasOlder"] and second["hasMore"]
    assert second["nextPollMs"] == 900


def test_byte_limited_page_before_points_to_oldest_delivered_block(app, transcript):
    app.settings["autoTranslate"] = False
    transcript.write_bytes(event("测" * 60_000) + event("试" * 60_000, step=2))
    first = app.poll({"viewId": "panel"})
    latest, = first["changes"]
    assert latest["step"] == 2 and first["before"] == latest["id"] and first["hasOlder"]
    second = app.poll({"viewId": "panel", "cursor": first["cursor"], "before": first["before"]})
    assert second["changes"][0]["step"] == 1 and not second["hasOlder"]


@pytest.mark.parametrize("version", PROTOCOLS)
def test_initialize_batch_resources_metadata_and_eof(work_dir, version):
    with Client(work_dir, work_dir / "none") as client:
        info = client.rpc("initialize", protocolVersion=version)
        assert info["protocolVersion"] == version
        assert info["capabilities"] == {"tools": {}, "resources": {}}
        client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        client.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 0}})
        assert client.rpc("ping") == {}
        client.send([request("ping", rid=0), request("resources/read", {"uri": URI}, 2)])
        batch = client.receive()
        if version == "2025-03-26":
            assert {response["id"] for response in batch} == {0, 2}
        else:
            assert batch["error"]["code"] == -32600
        tools = client.rpc("tools/list")["tools"]
        assert [t["name"] for t in tools] == [
            "open_cot_translator", "cot_conversations", "cot_poll", "cot_translate", "cot_save_refined",
            "cot_settings", "cot_unload",
        ]
        assert tools[4]["_meta"] == {}
        assert all(t["_meta"] == {"ui": {"visibility": ["app"]}} for t in tools[1:4] + tools[5:])
        assert tools[0]["_meta"]["ui"] == {"resourceUri": URI}
        assert tools[0]["_meta"]["com.google.antigravity/ui"]["entrypoints"] == [
            {"type": "aux_pane", "title": "思维链翻译", "hideFloatingComposer": True},
            {"type": "global", "title": "思维链翻译"},
        ]
        assert client.rpc("resources/templates/list") == {"resourceTemplates": []}
        resource, = client.rpc("resources/list")["resources"]
        assert resource["mimeType"] == MIME and resource["_meta"]["ui"]["prefersBorder"] is False
        for html in ("<div>初始</div>", "<div>修改</div>"):
            client.html.write_text(html, encoding="utf-8")
            content, = client.rpc("resources/read", uri=URI)["contents"]
            assert content["text"] == html and content["mimeType"] == MIME
        assert client.call("open_cot_translator")["cid"] is None


def test_cancel_zero_in_flight():
    transport = Transport(None)
    responses = []
    transport._accept(request("tools/call", rid=0), responses.append)
    transport._accept({"jsonrpc": "2.0", "method": "notifications/cancelled",
                       "params": {"requestId": 0}}, responses.append)
    transport._execute(transport.requests.get_nowait())
    assert responses[-1]["id"] == 0 and responses[-1]["error"]["code"] == -32800


def test_oversized_preview_bounded_and_transcript_reset(work_dir, transcript):
    transcript.write_bytes(event("测" * 110_000))
    with Client(work_dir, work_dir / "no-models") as client:
        first = client.poll()
        assert client.size <= 256 * 1024
        assert first["changes"][0]["previewTruncated"] is True
        transcript.write_bytes(event("Other", step=2))
        next_page = client.poll(first["cursor"])
        assert next_page["reset"] and next_page["cursor"] != first["cursor"]
        assert next_page["changes"][0]["op"] == "remove"
        assert next_page["changes"][-1]["en"] == "Other"
        assert next_page["activeModel"]["status"] == "error"


def await_translation(client, initial):
    page = initial
    start = time.monotonic()
    while time.monotonic() - start < 15:
        for change in page["changes"]:
            if change["state"] in ("done", "fallback"):
                return page, change
        time.sleep(0.05)
        page = client.poll(page["cursor"])
    pytest.fail(f"No translation, worker state {page['worker']}")


@real
def test_stdio_manual_translate_auto_cache_only_model_switch_and_rss(work_dir, transcript):
    with Client(work_dir) as client:
        client.rpc("initialize", protocolVersion=PROTOCOLS[-1])
        opened = client.call("open_cot_translator")
        raw = json.dumps(opened, ensure_ascii=False).encode()
        assert len(raw) <= 4096 and b"private" not in raw and b"Check" not in raw
        assert str(work_dir).encode() not in raw and opened["cid"] == "sample"
        assert opened["activeModel"]["id"] in ("pilot_lr2e5", "v1_full")
        listing = client.call("cot_conversations", query="private", limit=1)
        assert listing["conversations"][0]["thinkingCount"] == 1 and listing["suggestedCid"] == "sample"
        settings = client.call("cot_settings", expectedRevision=0, patch={"autoTranslate": False})
        assert settings["settingsRevision"] == 1
        client.send(request("tools/call", {"name": "cot_settings",
                                           "arguments": {"expectedRevision": 0, "patch": {}}}))
        assert client.receive()["error"]["data"]["settingsRevision"] == 1
        first = client.poll()
        assert first["worker"]["pid"] is None and first["server"]["cacheMisses"] == 0
        block, = first["changes"]
        assert block["state"] == "idle"
        reference = {"id": block["id"], "rev": block["rev"]}
        args = dict(viewId="panel", cid="sample")
        assert client.call("cot_translate", blocks=[dict(reference, rev="wrong")], **args)["stale"] == 1
        assert client.call("cot_translate", blocks=[reference], **args)["accepted"] == 1
        page, done = await_translation(client, first)
        assert "CPU" in done["zh"] and page["cursor"] != first["cursor"]
        assert page["server"]["cacheRows"] == 1
        print(f"stdio server RSS {page['server']['rssMiB']:.4f} MiB")
        assert client.call("cot_translate", blocks=[reference], **args)["cached"] == 1
        unloaded = client.call("cot_unload")["worker"]
        assert unloaded["state"] == "stopped" and unloaded["rssMiB"] == 0
        client.call("cot_settings", patch={"autoTranslate": True})
    transcript.write_bytes(event("Check GPU."))
    with Client(work_dir) as client:
        page = client.poll()
        assert page["server"]["cacheHits"] == 0 and page["server"]["cacheMisses"] == 0
        assert page["worker"]["pid"] is None and page["worker"]["queued"] == 0
        assert "GPU" in page["changes"][0]["zh"] and "CPU" not in page["changes"][0]["zh"]
        assert client.poll(page["cursor"])["changes"] == []
        switch = client.call("cot_settings", patch={"modelSelection": "pilot_lr1e5"})
        assert switch["modelGeneration"] == page["modelGeneration"] + 1
        assert client.call("open_cot_translator")["worker"]["state"] == "stopped"


@real
def test_auto_translate_nonblocking_poll_ping_and_eof_kills_worker(work_dir, transcript):
    actual = None
    try:
        with Client(work_dir) as client:
            page = client.poll()
            assert page["changes"][0]["state"] == "queued"
            with transcript.open("ab") as stream:
                stream.write(event("I need to check the code and the behavior of the application, " * 100, 2))
            page = client.poll(page["cursor"])
            assert [(b["step"], b["state"]) for b in page["changes"] if b["step"] == 2] == [(2, "queued")]
            started = time.monotonic()
            while page["worker"]["state"] != "busy":
                assert time.monotonic() - started < 10
                time.sleep(0.03)
                page = client.poll(page["cursor"])
            actual = ProcessHandle(page["worker"]["pid"])
            start = time.monotonic()
            assert client.rpc("ping") == {}
            current = client.poll(page["cursor"])
            assert time.monotonic() - start < 0.8
            assert current["worker"]["state"] == "busy"
        assert actual.wait(3000)
    finally:
        if actual:
            actual.close()
