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

from cot_translator.cache import SegmentCache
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

    def submit(key, masked, mapping, tag, *, explicit):
        result = {"masked_zh": "已翻译。", "beam_used": key.beam_mode, "fallbacks": 0, "ms": 1}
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
    transcript.write_bytes(event("Review the changes.", status=status))
    first = app.poll({"viewId": "panel"})
    block, = first["changes"]
    assert block["state"] == "idle" and app.manager.completed.empty()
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
    app.translate({"cid": "sample", "blocks": [{"id": failed["id"], "rev": failed["rev"]}]})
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
    app.tick()
    second = app.poll({"viewId": "panel", "limit": 1, "cursor": first["cursor"], "before": first["before"]})
    changes = {change["step"]: change for change in second["changes"]}
    assert changes[3]["state"] == "done" and changes[2]["state"] == "queued"
    assert second["before"] == changes[2]["id"] and second["hasOlder"]
    third = app.poll({"viewId": "panel", "limit": 1, "cursor": second["cursor"], "before": second["before"]})
    assert third["changes"][0]["step"] == 1
    assert not third["hasOlder"] and not third["catchingUp"] and not third["hasMore"]


def test_model_save_poll_manual_edit_and_force_nmt(app, transcript):
    transcript.write_bytes(event("Review the code."))
    first = app.poll({"viewId": "a"})
    block, = first["changes"]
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
    request = {"viewId": "a", "cid": "sample", "blocks": [{"id": block["id"], "rev": block["rev"]}]}
    assert app.translate(request)["results"][0]["state"] == "refined"
    assert app.translate(dict(request, force=True))["accepted"] == 1
    assert app.cache.get_refined("sample", block["id"], block["rev"]) is None
    app.tick()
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
        assert page["server"]["cacheHits"] == 1 and page["server"]["cacheMisses"] == 0
        assert page["worker"]["pid"] is None and page["worker"]["queued"] == 0
        assert "GPU" in page["changes"][0]["zh"] and "CPU" not in page["changes"][0]["zh"]
        assert client.poll(page["cursor"])["changes"] == []
        switch = client.call("cot_settings", patch={"modelSelection": "pilot_lr1e5"})
        assert switch["modelGeneration"] == page["modelGeneration"] + 1
        assert client.call("open_cot_translator")["worker"]["state"] == "stopped"


@real
def test_auto_translate_nonblocking_poll_ping_and_eof_kills_worker(work_dir, transcript):
    transcript.write_bytes(event("I need to check the code and the behavior of the application, " * 100))
    actual = None
    try:
        with Client(work_dir) as client:
            page = client.poll()
            assert page["changes"][0]["state"] == "queued"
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
