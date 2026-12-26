import http.client
import json
import os
import queue
import socket
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from cot_translator import mcp_server
from cot_translator.cache import SegmentCache, cache_key
from cot_translator.mcp_server import RefinementOnlyApp, build_refine_prompt
from cot_translator.sidecar_server import MAX_BODY, TOKEN_NAMES, SidecarServer
from cot_translator.transcript import ConversationService
from cot_translator.worker_manager import WorkerProcess

TOKEN = "only-in-header"
LOCKED = {"viewId": "panel", "cid": "A", "follow": False, "active": True}


def append(root, cid, text, step=1, **fields):
    path = root / "brain" / cid / ".system_generated/logs/transcript.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as stream:
        stream.write(json.dumps({"step_index": step, "status": "DONE", "thinking": text,
                                 "type": "PLANNER_RESPONSE", **fields}).encode() + b"\n")
    return path


@pytest.fixture
def options(work_dir, monkeypatch):
    for key in (*TOKEN_NAMES, "ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN", "COT_MODEL_DIR"):
        monkeypatch.delenv(key, raising=False)
    html = work_dir / "panel.html"
    html.write_bytes(b"<!doctype html><script>void 0</script>")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return SimpleNamespace(html=html, data_dir=work_dir / "cache", models_dir=work_dir / "models",
                           intra_threads=4, brain_dir=work_dir / "brain", port=port, token=TOKEN)


@pytest.fixture
def server(options):
    with SidecarServer(options) as instance:
        thread = threading.Thread(target=instance.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield instance
        finally:
            instance.shutdown()
            thread.join(timeout=3)
            assert not thread.is_alive()


def request(server, path, args=None, *, headers=None, token=TOKEN, raw=None, method="POST"):
    sent = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        sent["X-Sidecar-Token"] = token
    sent.update(headers or {})
    body = raw if raw is not None else json.dumps(args if args is not None else {}).encode()
    with closing(http.client.HTTPConnection(*server.server_address, timeout=5)) as conn:
        conn.request(method, path, body=None if method == "GET" else body, headers=sent)
        response = conn.getresponse()
        assert response.getheader("Cache-Control") == "no-store"
        assert response.getheader("Referrer-Policy") == "no-referrer"
        assert response.getheader("X-Content-Type-Options") == "nosniff"
        assert response.getheader("Access-Control-Allow-Origin") is None
        assert response.getheader("Connection") == "close"
        data = response.read()
        if response.getheader("Content-Type").startswith("application/json"):
            return response.status, json.loads(data)
        assert response.getheader("Content-Type") == "text/html; charset=utf-8"
        return response.status, data


def poll(server, **extra):
    status, reply = request(server, "/api/cot_poll", {**LOCKED, **extra})
    assert status == 200, reply
    return reply["result"]


def snapshot(server):
    block, = (row for row in poll(server)["changes"] if row["op"] == "upsert")
    return {"viewId": "panel", "cid": "A", "block_id": block["id"], "rev": block["rev"]}


def test_startup_fails_closed_and_prefers_ui_token(options, monkeypatch):
    options.token = None
    with pytest.raises(ValueError, match="token"):
        SidecarServer(options)
    for name, value in zip(TOKEN_NAMES, ["first", "second", "third"]):
        monkeypatch.setenv(name, value)
    with SidecarServer(options) as instance:
        assert instance.token == b"first"
        assert instance.server_address == ("127.0.0.1", options.port)
        assert instance.owner.commands.maxsize == 64
        owner = instance.owner.thread
    assert not owner.is_alive()
    for port in [0, -1, 65536, None]:
        options.port = port
        with pytest.raises(ValueError, match="port"):
            SidecarServer(options)


def test_auth_origin_host_and_static_shell(server, options, capsys):
    api = "/api/cot_conversations"
    for path in ("/", "/panel.html?token=do-not-log&conversationId=%3Cscript%3E"):
        assert request(server, path, token=None, method="GET") == (200, options.html.read_bytes())
    for token in (None, "incorrect"):
        assert request(server, api, token=token)[0] == 401
    # Larger than the handler's input buffer, right at the safe drain limit.
    assert request(server, api, token=None, raw=b" " * 65536) == (
        401, {"ok": False, "code": -32000, "error": "Unauthorized"})
    assert request(server, api + "?token=" + TOKEN, token=None)[0] == 200
    assert request(server, api + "?token=" + TOKEN, token="wrong")[0] == 401
    for host in ("localhost", "127.0.0.1", "[::1]"):
        assert request(server, api, headers={"Host": f"{host}:{options.port}"})[0] == 200
    for host in ("example.org", "127.0.0.1:0", f"localhost.invalid:{options.port}"):
        assert request(server, api, headers={"Host": host})[0] == 403
        assert request(server, "/", headers={"Host": host}, method="GET")[0] == 403
    for origin in ("null", "http://127.0.0.1:3000", "http://localhost:40", "http://[::1]:8080",
                   "https://127.0.0.1:3000", "https://localhost", "https://[::1]:8080",
                   "http://cot-translator.localhost:5387", "https://pane.cot-translator.localhost",
                   "plugin://cot-translator", "plugin://cot-translator:5387", "vscode-webview://frame-1"):
        assert request(server, api, headers={"Origin": origin})[0] == 200
    for origin in ("https://attacker.invalid", "http://localhost.invalid", "http://localhost@attacker",
                   "http://127.0.0.1:80/a", "http://[::1]:0", "https://evil.example",
                   "https://pane.localhost.evil.com", "https://pane.localhost:65536",
                   "plugin://cot-translator:0", "plugin://cot-translator/path", "vscode-webview://pane/path"):
        assert request(server, api, headers={"Origin": origin})[0] == 403
    captured = capsys.readouterr()
    assert not captured.err and "do-not-log" not in captured.out and TOKEN not in captured.out


def test_gateway_forwarded_hosts_for_panel_and_api(server, options):
    for host in ("localhost:5387", "127.0.0.1:9999", "[::1]:5387", "localhost", "127.0.0.1", "[::1]",
                 "cot-translator", "cot-translator.localhost:5387", "pane.cot-translator.localhost",
                 "plugin_1:1", "cot-translator.sidecar", "pane.local:65535", "cot-translator.internal:5387"):
        headers = {"Host": host}
        assert request(server, "/panel.html", headers=headers, token=None, method="GET") == (
            200, options.html.read_bytes())
        assert request(server, "/api/cot_conversations", headers=headers)[0] == 200
    for host in ("evil.example:5387", "evil.com:8080", "127.0.0.1.evil.com", "localhost:65536",
                 "plugin:0", "pane.localhost:", "pane..localhost", "localhost@evil.com", "", "a,b"):
        assert request(server, "/panel.html", headers={"Host": host}, method="GET")[0] == 403
        assert request(server, "/api/cot_conversations", headers={"Host": host})[0] == 403
    duplicate = {"Host": "localhost:5387", "host": "cot-translator"}
    assert request(server, "/panel.html", headers=duplicate, method="GET")[0] == 403
    assert request(server, "/api/cot_conversations", headers=duplicate)[0] == 403
    assert request(server, "/api/cot_conversations", headers={"Host": "cot-translator"}, token=None)[0] == 401


def test_http_validation_errors_and_revision_conflicts(server, monkeypatch):
    api = "/api/cot_settings"
    assert request(server, "/not-a-route", method="GET")[0] == 404
    for name in ("open_cot_translator", "unknown", "cot_settings/extra"):
        assert request(server, "/api/" + name)[0] == 404
    for raw in (b"[1]", b"null", b"{", b"\xff"):
        assert request(server, api, raw=raw)[0] == 400
    assert request(server, api, headers={"Content-Type": "text/plain"})[0] == 415
    # A length above the bound is rejected before trying to read the body.
    assert request(server, api, headers={"Content-Length": str(MAX_BODY + 1)})[0] == 413
    assert request(server, api, {"patch": {"unsupported": 1}}) == (
        400, {"ok": False, "code": -32602, "error": "Unknown or missing tool argument"})
    patch = {"patch": {"autoTranslate": False}, "expectedRevision": 0}
    assert request(server, api, patch)[0] == 200
    status, conflict = request(server, api, patch)
    assert status == 409 and not conflict["ok"] and conflict["code"] == -32001
    assert conflict["data"] == {"settingsRevision": 1}
    assert request(server, "/api/cot_unload")[0] == 200
    assert request(server, "/api/cot_translate", LOCKED)[0] == 400

    def full(_):
        raise queue.Full

    monkeypatch.setattr(server.owner.commands, "put_nowait", full)
    assert request(server, api, patch) == (503, {"ok": False, "code": -32000, "error": "Server busy"})


def test_owner_ticks_before_commands_and_closes_on_its_thread(options, monkeypatch):
    events = []
    idle = threading.Event()

    class Probe:
        def __init__(self, args):
            events.append(("init", threading.current_thread().name))

        def tick(self):
            events.append(("tick", threading.current_thread().name))
            idle.set()

        def close(self):
            events.append(("close", threading.current_thread().name))

    monkeypatch.setattr("cot_translator.sidecar_server.App", Probe)
    with SidecarServer(options) as instance:
        assert idle.wait(2)
        instance.owner.call(lambda app: events.append(("command", threading.current_thread().name)))
    assert {name for _, name in events} == {"app-owner"}
    order = [method for method, _ in events]
    assert order[0] == "init" and order[-1] == "close"
    assert order[order.index("command") - 2:order.index("command")] == ["tick", "tick"]


def test_locked_pane_waits_for_first_log_while_four_other_conversations_write(server, work_dir):
    jobs = []

    def watch(app):
        app.fp = "fixture"
        app.manager.submit = lambda key, masked, mapping, tag, **kw: jobs.append((masked, tag.block_id)) or True
        app.tracker.service.get = lambda: {
            cid: {"state": {"runState": "RUN_STATE_RUNNING"}} for cid in "BCDE"
        }

    server.owner.call(watch)
    for cid in "BCDE":
        append(work_dir, cid, f"Foreign {cid}.")
    first = poll(server)
    assert first["cid"] == "A" and not first["changes"] and not jobs
    assert first["suggestedActive"]["cid"] in "BCDE"
    with ThreadPoolExecutor(max_workers=4) as writers:
        for step in range(2, 7):
            writing = [writers.submit(append, work_dir, cid, f"Foreign {cid} updated.", step) for cid in "BCDE"]
            if step >= 3:
                append(work_dir, "A", "Only the owning conversation.", step)
            for future in writing:
                future.result()
            server.owner.call(lambda app: app.tracker.scan(force=True))
            result = poll(server, cursor=first["cursor"])
            assert result["cid"] == "A"
            if step == 2:
                assert not result["changes"] and not jobs
            else:
                block, = result["changes"]
                assert block["en"] == "Only the owning conversation."
                assert jobs[-1][1] == block["id"]
            first = result
    assert len(jobs) == 4 and all("Foreign" not in text for text, _ in jobs)
    assert server.owner.call(lambda app: set(app.readers)) == {"A"}
    assert server.owner.call(lambda app: {item.cid for item in app.translations.values()}) == {"A"}


@pytest.mark.parametrize(("metadata", "project", "environment"), [
    ({"projectId": "one", "environmentId": "two"}, "one", "two"),
    ({"projectId": "one"}, "one", None),
    ({"projectId": "outside-of-project", "environmentId": "two"}, None, None),
    ({"environmentId": "orphan"}, None, None),
])
def test_refine_server_prompt_and_project_scope(server, work_dir, monkeypatch, metadata, project, environment):
    text = "Keep the following intact.\n````py\npass\n````"
    append(work_dir, "A", text)
    args = snapshot(server)
    calls = []

    def get(self, cid):
        assert threading.current_thread().name != "app-owner"
        calls.append(cid)
        return {"id": cid, "metadata": metadata}

    def create(self, prompt, **kwargs):
        assert threading.current_thread().name != "app-owner"
        calls.append((prompt, kwargs))
        return {"conversation": {"id": "helper"}}

    monkeypatch.setattr(ConversationService, "get_conversation", get)
    monkeypatch.setattr(ConversationService, "create_conversation", create)
    for bad in ({"prompt": "injected"}, {"cid": "B"}, {"block_id": "bad"}, {"rev": "stale"}, {"viewId": "missing"}):
        assert request(server, "/api/cot_refine", {**args, **bad})[0] == 400
    assert calls == []
    for _ in range(2):
        assert request(server, "/api/cot_refine", args) == (
            200, {"ok": True, "result": {"dispatched": True, "conversationId": "helper"}})
    assert len(calls) == 2 and calls[0] == "A"
    prompt, kwargs = calls[1]
    assert kwargs == {"title": "AI 精翻", "project_id": project, "environment_id": environment, "tags": ["cot-refine"]}
    assert prompt == build_refine_prompt("A", args["block_id"], args["rev"], text)
    assert prompt.startswith("[COT_REFINE_TASK]\n") and prompt.endswith("\n`````text\n" + text + "\n`````")
    params = json.loads(prompt.splitlines()[3])
    assert params == {"cid": "A", "block_id": args["block_id"], "rev": args["rev"], "zh": "在这里填入完整译文",
                      "source_tag": "ai-refine", "save_for_finetune": True}
    poll(server, active=False)
    assert request(server, "/api/cot_refine", args)[0] == 400


def test_refine_does_not_block_polls_and_coalesces_simultaneous_requests(server, work_dir, monkeypatch):
    append(work_dir, "A", "Review the code.")
    args = snapshot(server)
    started, release = threading.Event(), threading.Event()
    creates = []
    monkeypatch.setattr(ConversationService, "get_conversation", lambda self, cid: {"id": cid})

    def create(self, *a, **kw):
        creates.append(True)
        started.set()
        assert release.wait(4)
        return {"conversation": {"id": "new"}}

    monkeypatch.setattr(ConversationService, "create_conversation", create)
    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(request, server, "/api/cot_refine", args)
        try:
            assert started.wait(2)
            second = pool.submit(request, server, "/api/cot_refine", args)
            assert pool.submit(poll, server).result(timeout=2)["cid"] == "A"
        finally:
            release.set()
        assert first.result() == second.result() and first.result()[0] == 200
    assert creates == [True]


def test_refine_rejects_incomplete_source_and_handles_unavailable_service(server, work_dir, monkeypatch):
    path = append(work_dir, "A", "Incomplete...", truncated_fields=["thinking"])
    assert request(server, "/api/cot_refine", snapshot(server))[0] == 400
    path.write_bytes(json.dumps({"thinking": "Complete.", "status": "DONE"}).encode() + b"\n")
    args = snapshot(server)
    assert request(server, "/api/cot_refine", args)[0] == 503
    monkeypatch.setattr(ConversationService, "get_conversation", lambda self, cid: {"id": cid})
    attempts = []

    def timeout(self, *a, **kw):
        attempts.append(1)
        raise TimeoutError("ambiguous")

    monkeypatch.setattr(ConversationService, "create_conversation", timeout)
    for _ in range(2):
        assert request(server, "/api/cot_refine", args)[0] == 502
    assert attempts == [1]


def test_connect_rpc_headers_bodies_timeouts_and_loopback_only(options, monkeypatch):
    monkeypatch.setenv("ANTIGRAVITY_CSRF_TOKEN", "csrf")
    calls = []

    class Connection:
        status = 200

        def __init__(self, address, timeout):
            self.address, self.timeout = address, timeout

        def request(self, method, path, body, headers):
            assert method == "POST"
            assert headers == {"Content-Type": "application/json", "Connect-Protocol-Version": "1",
                               "x-antigravity-csrf-token": "csrf"}
            calls.append((self.address, self.timeout, path, json.loads(body)))

        def getresponse(self):
            return self

        def read(self, size):
            return b'{"id":"A"}'

        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    service = ConversationService()
    for address in ["0.0.0.0:1", "127.0.0.2:4000", "localhost:0", "localhost:65536", "localhost.evil:1",
                    "127.0.0.1@evil.test:1", "http://localhost:2/redirect", "https://127.0.0.1:2", "[::2]:34"]:
        monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", address)
        assert service.get_conversation("A") is None
        with pytest.raises(ConnectionError):
            service.create_conversation("task")
        service.expires = 0
        assert service.get() is None
    assert calls == []
    for address in ("[::1]:9", "localhost:9", "127.0.0.1:9"):
        monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", address)
        assert service.get_conversation("A") == {"id": "A"}
        assert calls[-1] == (address, 2.0, "/product.v1.ConversationService/GetConversation", {"conversationId": "A"})
    service.create_conversation("task", title="精翻", tags=["tag"], model="flash",
                                project_id="proj", environment_id="env")
    assert calls[-1][1:] == (5.0, "/product.v1.ConversationService/CreateConversation", {
        "prompt": [{"text": "task"}], "title": "精翻", "tags": ["tag"], "model": "flash",
        "projectId": "proj", "environmentId": "env",
    })
    for project in (None, "", "  ", "outside-of-project"):
        service.create_conversation("task", project_id=project, environment_id="orphan")
        assert calls[-1][-1] == {"prompt": [{"text": "task"}]}
    before = len(calls)
    def no_reply(self):
        raise TimeoutError

    monkeypatch.setattr(Connection, "getresponse", no_reply)
    with pytest.raises(TimeoutError):
        service.create_conversation("ambiguous")
    assert len(calls) == before + 1


def save_via_mcp(options, args):
    requests = [
        ("initialize", {}), ("tools/list", {}), ("resources/list", {}),
        ("tools/call", {"name": "open_cot_translator"}),
        ("tools/call", {"name": "cot_save_refined", "arguments": args}),
    ]
    messages = [{"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
                for rid, (method, params) in enumerate(requests)]
    env = dict(os.environ, PYTHONPATH=str(Path("src").resolve()))
    proc = subprocess.run(
        [sys.executable, "-B", "-u", "-X", "utf8", "-m", "cot_translator.mcp_server", "--mcp-tools-only",
         "--data-dir", str(options.data_dir), "--brain-dir", str(options.brain_dir)],
        input=b"".join(json.dumps(msg).encode() + b"\n" for msg in messages),
        env=env, capture_output=True, check=True, timeout=12,
    )
    assert not proc.stderr
    replies = {msg["id"]: msg for msg in map(json.loads, proc.stdout.splitlines())}
    assert replies[0]["result"]["capabilities"] == {"tools": {}}
    tool, = replies[1]["result"]["tools"]
    assert tool["name"] == "cot_save_refined" and not tool["_meta"]
    assert replies[2]["error"]["code"] == -32601
    assert replies[3]["error"]["code"] == -32602
    return replies[4]["result"]["structuredContent"]


def test_mcp_only_wal_changes_reach_older_cards_and_manual_edits_win(server, options, work_dir):
    path = append(work_dir, "A", "Review the code.")
    with path.open("ab") as stream:
        stream.write(b'{"type":"USER_INPUT"}\n' * 520)
    append(work_dir, "A", "Another thought.", step=2)
    first = poll(server)
    assert first["catchingUp"]
    page = poll(server)
    old, latest = page["changes"]
    assert old["id"] != latest["id"]
    args = {"cid": "A", "block_id": old["id"], "rev": old["rev"], "zh": "精翻。"}
    version = server.owner.call(lambda app: app.cache.data_version())
    saved = save_via_mcp(options, args)
    assert saved["saved"] and saved["feedbackCount"] == 1
    assert server.owner.call(lambda app: app.cache.data_version()) != version
    page = poll(server, limit=1, cursor=page["cursor"])
    change, = page["changes"]
    assert change["id"] == old["id"] and change["zh"] == "精翻。"
    assert save_via_mcp(options, dict(args, zh="再次精翻。"))["saved"]
    for text in ("手改。", "最新手改。"):
        manual = dict(args, zh=text, source_tag="manual-edit")
        assert request(server, "/api/cot_save_refined", manual)[1]["result"]["saved"]
    page = poll(server, limit=1, cursor=page["cursor"])
    assert page["changes"][0]["zh"] == "最新手改。"
    before = server.owner.call(lambda app: app.cache.list_feedback())
    delayed = save_via_mcp(options, args)
    assert not delayed["saved"] and delayed["sourceTag"] == "manual-edit"
    assert server.owner.call(lambda app: app.cache.list_feedback()) == before
    assert poll(server, limit=1, cursor=page["cursor"])["changes"] == []
    refined = poll(server)["changes"][0]
    assert refined["refinedBy"] == "manual-edit" and refined["zh"] == "最新手改。"


def test_save_only_is_lazy_targeted_and_uses_read_only_nmt_lookup(options, work_dir, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected model, worker, scanner, tracker or cache hit write")

    for name in ("ModelRegistry", "WorkerManager", "ThreadPoolExecutor", "ConversationTracker"):
        monkeypatch.setattr(mcp_server, name, forbidden)
    monkeypatch.setattr(SegmentCache, "get", forbidden)
    app = RefinementOnlyApp(options)
    app.tick()
    assert app.cache is None and not options.data_dir.exists()
    with pytest.raises(ValueError):
        app.call({"name": "cot_save_refined", "arguments": {"cid": "../B", "block_id": "i", "rev": "r", "zh": "改"}})
    assert app.cache is None and not options.data_dir.exists()
    path = append(work_dir, "A", "Earlier.", step=0)
    with path.open("ab") as stream:
        stream.write(b'{"type":"USER_INPUT"}\n' * 520)
    append(work_dir, "A", "Review the code.")
    reader = mcp_server.TranscriptReader(options.brain_dir, "A")
    reader.poll()
    target, = reader.poll()
    with closing(SegmentCache(options.data_dir)) as cache:
        cache.publish_decoder("active", 2)
        cache.put(cache_key("Review the code.", "active", 2), {"masked_zh": "初译。", "beam_used": 2})
        cache.put(cache_key("Review the code.", "other", 2), {"masked_zh": "错误。", "beam_used": 2})
    args = {"cid": "A", "block_id": target.id, "rev": target.rev, "zh": "检查代码。"}
    with closing(app):
        assert app.call({"name": "cot_save_refined", "arguments": args})["structuredContent"]["saved"]
        assert app.cache.list_feedback()[0]["nmt_zh"] == "初译。"
        assert app.cache.stats()["cacheHits"] == 0
        with pytest.raises(ValueError, match="Stale"):
            app.call({"name": "cot_save_refined", "arguments": dict(args, rev="old")})


def test_save_only_resolves_full_source_beyond_live_scan_budget(options, work_dir):
    path = append(work_dir, "A", "Prefix...suffix", truncated_fields=["thinking"])
    padding = b"{}\n" * 2300
    path.write_bytes(padding + path.read_bytes())
    full = path.with_name("transcript_full.jsonl")
    full.write_bytes(path.read_bytes().replace(b"Prefix...suffix", b"Prefix complete suffix"))
    # Derive the expected identity/revision from an independent full log read.
    reader = mcp_server.TranscriptReader(options.brain_dir, "A")
    block, = reader.poll(limit=2400)
    assert block.pending_full
    reader._pending[block.id].retry_at = 0
    reader.poll()
    assert block.en == "Prefix complete suffix"
    args = {"cid": "A", "block_id": block.id, "rev": block.rev, "zh": "完整原文"}
    with closing(RefinementOnlyApp(options)) as app:
        app.call({"name": "cot_save_refined", "arguments": args})
        assert app.cache.list_feedback()[0]["src_en"] == block.en


def test_worker_strips_host_credentials_before_spawn(monkeypatch):
    secrets = (*TOKEN_NAMES, "ANTIGRAVITY_CSRF_TOKEN", "ANTIGRAVITY_LS_ADDRESS",
               "ANTIGRAVITY_FUTURE_KEY", "SIDECAR_TOKEN", "X_SIDECAR_TOKEN")
    for name in secrets:
        monkeypatch.setenv(name, "private")
    monkeypatch.setenv("KEEP_WORKER_CONFIG", "yes")
    received = {}

    def capture(*args, env, **kwargs):
        received.update(env)
        raise OSError("spawn intercepted")

    monkeypatch.setattr(subprocess, "Popen", capture)
    with pytest.raises(OSError, match="intercepted"):
        WorkerProcess(threading.Event())
    assert not set(secrets).intersection(received)
    assert received["KEEP_WORKER_CONFIG"] == "yes" and "PYTHONPATH" in received
    assert all(os.environ[key] == "private" for key in secrets)
