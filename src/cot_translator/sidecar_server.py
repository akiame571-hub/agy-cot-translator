"""Loopback Antigravity sidecar. All mutable translator state belongs to one thread."""

from __future__ import annotations

import argparse
import hmac
import json
import os
import queue
import re
import signal
import threading
import time
from concurrent.futures import Future
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from .cache import RevisionConflict
from .mcp_server import App, _encode, add_app_arguments
from .transcript import ConversationService

TOKEN_NAMES = ("ANTIGRAVITY_SIDECAR_UI_TOKEN", "ANTIGRAVITY_SIDECAR_AUTH_TOKEN",
               "ANTIGRAVITY_SIDECAR_WEB_TOKEN")
TOOLS = {"cot_poll", "cot_conversations", "cot_translate", "cot_save_refined", "cot_settings",
         "cot_unload", "cot_refine"}
MAX_BODY = 512 * 1024
MAX_DRAIN = 64 * 1024
SECURITY_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                    "X-Content-Type-Options": "nosniff"}


def _host_allowed(host: str) -> bool:
    # The desktop gateway forwards its own authority, including its listening port.
    match = re.fullmatch(
        r"(?:127\.0\.0\.1|\[::1\]|[a-z0-9_-]+|(?:[a-z0-9_-]+\.)+(?:localhost|sidecar|local|internal))"
        r"(?::([0-9]{1,5}))?", host, re.ASCII | re.IGNORECASE,
    )
    return bool(match and (match[1] is None or 1 <= int(match[1]) <= 65535))


def _origin_allowed(origin):
    if origin is None or origin == "null":
        return True
    if re.fullmatch(r"vscode-webview://[a-zA-Z0-9._-]+", origin):
        return True
    match = re.fullmatch(
        r"(?:https?://(?:(?:[a-z0-9-]+\.)*localhost|127\.0\.0\.1|\[::1\])|plugin://[a-z0-9._-]+)"
        r"(?::([0-9]{1,5}))?", origin, re.ASCII | re.IGNORECASE,
    )
    return bool(match and (match[1] is None or 1 <= int(match[1]) <= 65535))


class AppOwner:
    def __init__(self, args):
        self.commands = queue.Queue(maxsize=64)
        self.stopping = threading.Event()
        self.ready = Future()
        self.thread = threading.Thread(target=self._run, args=(args,), name="app-owner")
        self.thread.start()
        self.ready.result()

    def _run(self, args):
        try:
            app = App(args)
        except BaseException as exc:
            self.ready.set_exception(exc)
            return
        self.ready.set_result(None)
        try:
            while not self.stopping.is_set():
                try:
                    fn, done, box = self.commands.get(timeout=0.1)
                except queue.Empty:
                    app.tick()
                    continue
                try:
                    app.tick()
                    if not done.is_set():
                        box["result"] = fn(app)
                except Exception as exc:
                    box["error"] = exc
                finally:
                    done.set()
                    del fn, box
        finally:
            self.stopping.set()
            app.close()

    def call(self, fn):
        if self.stopping.is_set():
            raise queue.Full
        done, box = threading.Event(), {}
        self.commands.put_nowait((fn, done, box))
        if not done.wait(12):
            done.set()  # Skip a timed-out command still waiting in the queue.
            raise queue.Full
        if "error" in box:
            raise box["error"]
        return box["result"]

    def close(self):
        self.stopping.set()
        self.thread.join()


class ServiceError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _create_refinement(snapshot):
    service = ConversationService()
    cid = snapshot["cid"]
    try:
        source = service.get_conversation(cid)
    except OSError:
        source = None
    if source is None:
        raise ServiceError(503, "Conversation service unavailable")
    if not isinstance(source, dict) or not source or source.get("id", source.get("conversationId", cid)) != cid:
        raise ServiceError(502, "Conversation lookup failed")
    metadata = source.get("metadata", {})
    if not isinstance(metadata, dict):
        raise ServiceError(502, "Invalid conversation metadata")
    project = metadata.get("projectId")
    environment = metadata.get("environmentId")
    if not isinstance(project, str) or project.strip() in ("", "outside-of-project"):
        project = environment = None
    elif not isinstance(environment, str) or not environment.strip():
        environment = None
    try:
        created = service.create_conversation(snapshot["prompt"], title="AI 精翻", project_id=project,
                                              environment_id=environment, tags=["cot-refine"])
    except (ValueError, OSError) as exc:
        raise ServiceError(502, "Conversation creation failed") from exc
    conversation = created.get("conversation", created) if isinstance(created, dict) else None
    if not isinstance(conversation, dict):
        raise ServiceError(502, "Invalid conversation creation response")
    identity = conversation.get("id") or conversation.get("conversationId")
    if not isinstance(identity, str) or not identity.strip():
        raise ServiceError(502, "Missing created conversation ID")
    return {"dispatched": True, "conversationId": identity}


class SidecarServer(ThreadingHTTPServer):
    request_queue_size = 32
    daemon_threads = False

    def __init__(self, args):
        if not args.port or not 1 <= args.port <= 65535:
            raise ValueError("A port in 1..65535 is required")
        token = getattr(args, "token", None) or next(
            (os.environ[key] for key in TOKEN_NAMES if os.environ.get(key, "").strip()), ""
        )
        if not token.strip():
            raise ValueError("A Sidecar UI token is required")
        self.token = token.encode()
        self.panel = args.html.read_bytes()
        self.slots = threading.BoundedSemaphore(16)
        self.refinements = {}
        self.refine_lock = threading.Lock()
        self.owner = None
        super().__init__(("127.0.0.1", args.port), SidecarHandler)
        try:
            self.owner = AppOwner(args)
        except BaseException:
            self.server_close()
            raise

    def process_request(self, request, client_address):
        request.settimeout(15)
        if not self.slots.acquire(blocking=False):
            try:
                body = _encode({"ok": False, "code": -32000, "error": "Server busy"})
                headers = "".join(f"{k}: {v}\r\n" for k, v in SECURITY_HEADERS.items())
                request.sendall(("HTTP/1.0 503 Service Unavailable\r\n" + headers +
                                 f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body)
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def server_close(self):
        super().server_close()
        if self.owner:
            self.owner.close()
            self.owner = None

    def refine(self, args):
        snapshot = self.owner.call(lambda app: app.prepare_refine(args))
        key = (snapshot["cid"], snapshot["block_id"], snapshot["rev"])
        # Share the result as well as the in-flight reservation. Keep ambiguous
        # CreateConversation failures until expiry to avoid a duplicate on retry.
        with self.refine_lock:
            now = time.monotonic()
            self.refinements = {k: v for k, v in self.refinements.items() if v[0] > now or not v[1].done()}
            dispatch = key not in self.refinements
            if dispatch:
                if len(self.refinements) >= 128:
                    raise queue.Full
                self.refinements[key] = (now + 60, Future())
            pending = self.refinements[key][1]
        if dispatch:
            try:
                pending.set_result((200, _create_refinement(snapshot)))
            except ServiceError as exc:
                # Keep only the public error, never a traceback referencing the
                # HTTP request, auth headers or potentially large source text.
                pending.set_result((exc.status, str(exc)))
                if exc.status == 503:
                    with self.refine_lock:
                        self.refinements.pop(key, None)
            except Exception:
                pending.set_result((500, "Internal error"))
                raise
        status, result = pending.result(timeout=8)
        if status != 200:
            raise ServiceError(status, result)
        return result


class SidecarHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # BaseHTTPRequestHandler includes the entire request target in its log.
        pass

    def end_headers(self):
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        super().end_headers()

    def _send(self, status, body, content_type="application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def _error(self, status, message, code=-32000, **extra):
        self._send(status, _encode({"ok": False, "code": code, "error": message, **extra}))

    def _valid_host(self):
        hosts = self.headers.get_all("Host", [])
        return len(hosts) == 1 and _host_allowed(hosts[0])

    def _body_length(self):
        lengths = self.headers.get_all("Content-Length", [])
        if ("Transfer-Encoding" in self.headers or len(lengths) != 1
                or not re.fullmatch(r"[0-9]{1,12}", lengths[0])):
            return None
        return int(lengths[0])

    def _reject_unread_post(self, length, status, message):
        # Winsock may reset the connection and discard the reply if we close
        # with unread request bytes. Only drain small, unambiguously framed bodies.
        if length is not None and 0 < length <= MAX_DRAIN:
            try:
                self.connection.settimeout(1.0)
                self.rfile.read(length)
            except OSError:
                pass
        self._error(status, message)

    def do_GET(self):
        if not self._valid_host():
            return self._error(403, "Forbidden")
        if self.path.partition("?")[0] not in ("/", "/panel.html"):
            return self._error(404, "Not found")
        self._send(200, self.server.panel, "text/html; charset=utf-8")

    def do_POST(self):
        path, _, query = self.path.partition("?")
        length = self._body_length()
        origins = self.headers.get_all("Origin", [])
        if not self._valid_host() or len(origins) > 1 or not _origin_allowed(self.headers.get("Origin")):
            return self._reject_unread_post(length, 403, "Forbidden")
        name = path.removeprefix("/api/")
        if not path.startswith("/api/") or name not in TOOLS:
            return self._reject_unread_post(length, 404, "Not found")
        token = self.headers.get("X-Sidecar-Token") or parse_qs(query).get("token", [""])[0]
        if not hmac.compare_digest(token.encode(), self.server.token):
            return self._reject_unread_post(length, 401, "Unauthorized")
        if self.headers.get_content_type() != "application/json":
            return self._reject_unread_post(length, 415, "Expected application/json")
        if length is None:
            return self._error(400, "Invalid body length", -32602)
        if length > MAX_BODY:
            return self._error(413, "Request too large")
        try:
            raw = self.rfile.read(length)
            args = json.loads(raw.decode("utf-8"))
            if len(raw) != length or not isinstance(args, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self._error(400, "Expected a JSON object", -32602)
        try:
            if name == "cot_refine":
                result = self.server.refine(args)
            else:
                params = {"name": name, "arguments": args}
                result = self.server.owner.call(lambda app: app.call(params)["structuredContent"])
            body = _encode({"ok": True, "result": result})
        except RevisionConflict as exc:
            return self._error(409, str(exc), -32001, data={"settingsRevision": exc.revision})
        except ValueError as exc:
            return self._error(400, str(exc)[:160], -32602)
        except (queue.Full, TimeoutError):
            return self._error(503, "Server busy")
        except ServiceError as exc:
            return self._error(exc.status, str(exc))
        except Exception:
            return self._error(500, "Internal error", -32603)
        self._send(200, body)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_app_arguments(parser)
    parser.set_defaults(html=Path(__file__).resolve().parents[2] / "dist/panel.html")
    parser.add_argument("--port", type=int, default=os.environ.get("ANTIGRAVITY_SIDECAR_WEB_PORT"))
    parser.add_argument("--token")
    args = parser.parse_args()
    if args.intra_threads < 1:
        parser.error("--intra-threads must be positive")
    try:
        server = SidecarServer(args)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    with server:
        # shutdown() must run on a different thread from serve_forever().
        stopped = threading.Event()
        signal.signal(signal.SIGINT, lambda *_: stopped.set())
        signal.signal(signal.SIGTERM, lambda *_: stopped.set())
        listener = threading.Thread(target=server.serve_forever, name="sidecar-http", args=(0.1,))
        listener.start()
        print(f"[sidecar] listening on 127.0.0.1:{args.port}", flush=True)
        try:
            while listener.is_alive() and not server.owner.stopping.is_set():
                if stopped.wait(0.25):
                    break
        finally:
            server.shutdown()
            listener.join()


if __name__ == "__main__":
    main()
