"""Dependency-free LF-delimited MCP transport and the offline translator application."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import re
import sys
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .cache import CacheKey, RevisionConflict, SegmentCache, SettingsStore, cache_key
from .corpus import domain_tag
from .model_registry import ModelRegistry, Selection
from .protect import verify_placeholders
from .runtime_text import RuntimeSegment, segment
from .transcript import DEFAULT_BRAIN_DIR, ConversationTracker, TranscriptReader
from .win32_native import get_process_memory
from .worker_manager import Tag, WorkerManager

VERSION = "0.1.0"
PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
URI = "ui://cot-translator/panel.html"
MIME = "text/html;profile=mcp-app"
RESOURCE = {"uri": URI, "name": "思维链翻译", "mimeType": MIME,
            "_meta": {"ui": {"prefersBorder": False}}}
PANEL = "<!doctype html><meta charset=utf-8><title>思维链翻译</title><p>思维链翻译面板尚未构建。</p>"
OPEN_META = {
    "ui": {"resourceUri": URI},
    "com.google.antigravity/ui": {"entrypoints": [
        {"type": "aux_pane", "title": "思维链翻译", "hideFloatingComposer": True},
        {"type": "global", "title": "思维链翻译"},
    ]},
}
APP_META = {"ui": {"visibility": ["app"]}}
STRING = {"type": "string", "minLength": 1, "maxLength": 256}
BOOL = {"type": "boolean"}
MODE = {"type": "string", "enum": ["bilingual", "zh", "en"]}
BEAM = {"type": "integer", "enum": [2, 4]}
LIMIT = {"type": "integer", "minimum": 1, "maximum": 100}


def _schema(properties, *required):
    return {"type": "object", "properties": properties, "required": list(required),
            "additionalProperties": False}


def _tool(name, description, schema, meta=APP_META):
    return {"name": name, "description": description, "inputSchema": schema, "_meta": meta}


TOOLS = [
    _tool("open_cot_translator", "打开离线思维链翻译面板。",
          _schema({"conversation_id": STRING, "mode": MODE}), OPEN_META),
    _tool("cot_conversations", "分页查看本机会话。",
          _schema({"cursor": STRING, "limit": LIMIT, "query": {"type": "string", "maxLength": 256},
                   "includeSubagents": BOOL})),
    _tool("cot_poll", "获取可见思维块和翻译状态。",
          _schema({"viewId": STRING, "cid": STRING, "follow": BOOL, "cursor": STRING,
                   "before": STRING, "limit": LIMIT}, "viewId")),
    _tool("cot_translate", "翻译指定版本的思维块。",
          _schema({"viewId": STRING, "cid": STRING, "beam": BEAM, "force": BOOL,
                   "blocks": {"type": "array", "minItems": 1, "maxItems": 8,
                              "items": _schema({"id": STRING, "rev": STRING}, "id", "rev")}},
                  "viewId", "cid", "blocks")),
    _tool("cot_save_refined", "保存指定对话与版本的精翻或手动校正译文。",
          _schema({"cid": STRING, "block_id": STRING, "rev": STRING,
                   "zh": {"type": "string", "minLength": 1, "maxLength": 200000},
                   "save_for_finetune": {**BOOL, "default": True},
                   "source_tag": {"type": "string", "enum": ["ai-refine", "manual-edit"],
                                  "default": "ai-refine"}},
                  "cid", "block_id", "rev", "zh"), {}),
    _tool("cot_settings", "保存面板和模型设置。",
          _schema({"expectedRevision": {"type": "integer", "minimum": 0},
                   "patch": _schema({"displayMode": MODE, "autoFollow": BOOL, "autoTranslate": BOOL,
                                     "beamMode": BEAM, "modelSelection": STRING,
                                     "idleTimeoutSec": {"type": "integer"}, "showCodeRaw": BOOL})},
                  "patch")),
    _tool("cot_unload", "卸载 CPU 翻译进程。", _schema({})),
]


def _encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _fence_count(text):
    count = 0
    opening = None
    for match in re.finditer(r"(?m)^[ \t]*(`{3,}|~{3,})(.*)$", text):
        marker, suffix = match.groups()
        if opening is None:
            opening = marker
            count += 1
        elif marker.startswith(opening) and not suffix.strip():
            opening = None
    return count, opening is not None


def _validate(value, schema):
    kind = schema["type"]
    expected = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool}[kind]
    if type(value) is not expected or ("enum" in schema and value not in schema["enum"]):
        raise ValueError("Invalid argument type or value")
    if kind == "object":
        props = schema["properties"]
        if value.keys() - props.keys() or set(schema["required"]) - value.keys():
            raise ValueError("Unknown or missing tool argument")
        for key, item in value.items():
            _validate(item, props[key])
    elif kind == "array":
        if not schema["minItems"] <= len(value) <= schema["maxItems"]:
            raise ValueError("Invalid array length")
        for item in value:
            _validate(item, schema["items"])
    elif kind == "integer" and not schema.get("minimum", value) <= value <= schema.get("maximum", value):
        raise ValueError("Integer out of range")
    elif kind == "string" and not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", len(value)):
        raise ValueError("Invalid string length")


@dataclass
class View:
    cid: str | None = None
    pinned_cid: str | None = None
    candidate_cid: str | None = None
    candidate_since: float = 0
    generation: int = -1
    cursor: str | None = None
    seen: dict = field(default_factory=dict)
    refinement_version: tuple | None = None
    touched: float = field(default_factory=time.monotonic)

    def resolve_cid(self, tracker: ConversationTracker, cid: str | None, follow: bool) -> str | None:
        if cid or self.pinned_cid is None:
            self.pinned_cid = cid or tracker.latest_top()
        elif follow:
            target = tracker.latest_top()
            if target and target != self.pinned_cid:
                if target != self.candidate_cid:
                    self.candidate_cid = target
                    self.candidate_since = self.touched
                if self.touched - self.candidate_since < 1.5:
                    return self.pinned_cid
                self.pinned_cid = target
        self.candidate_cid = None
        self.candidate_since = 0
        return self.pinned_cid


@dataclass
class Translation:
    tag: Tag
    parts: list[RuntimeSegment]
    keys: list[CacheKey | None]
    explicit: bool
    requested_beam: int
    provisional: bool
    forced: bool = False
    results: dict = field(default_factory=dict)
    submitted: set = field(default_factory=set)
    state: str = "queued"
    zh: str | None = None
    beam: int | None = None
    fallbacks: int = 0
    ms: float = 0

    def finish(self):
        if any(key and key not in self.results for key in self.keys):
            return
        pieces = []
        for part, key in zip(self.parts, self.keys):
            if not key:
                pieces.append(part.render())
                continue
            result = self.results[key]
            pieces.append(part.render(result["masked_zh"]))
            self.beam = max(self.beam or 0, result["beam_used"])
            self.fallbacks += result["fallbacks"]
            self.ms += result["ms"]
        self.zh = "".join(pieces)
        self.state = "fallback" if self.fallbacks else "done"
        self.parts.clear()
        self.keys.clear()
        self.results.clear()


class App:
    """A single application thread owns views, revisions, settings and block assembly."""

    def __init__(self, args):
        self.html = args.html
        self.store = SettingsStore(args.data_dir)
        self.settings = self.store.read()
        self.cache = SegmentCache(args.data_dir)
        self.registry = ModelRegistry(args.models_dir)
        self.tracker = ConversationTracker(args.brain_dir)
        self.readers = OrderedDict()
        self.views = {}
        self.translations = {}
        self.sequence = 0
        self.models, self.selection, self.fp = self._discover(self.settings["modelSelection"])
        self.manager = WorkerManager(self.selection.model.path if self.selection.model else None,
                                     args.intra_threads, self.settings["idleTimeoutSec"])
        self.scanner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="model-scan")
        self.scan = None
        self.next_scan = time.monotonic() + 2

    def _discover(self, preference):
        models = self.registry.discover()
        selection = self.registry.select(preference, models)
        try:
            fp = selection.model.fingerprint if selection.model else None
        except (OSError, ValueError):
            selection, fp = Selection(None, "error", "Model artifacts changed or unreadable"), None
        return models, selection, fp

    def _update_model(self, snapshot, force=False):
        models, selected, fp = snapshot
        if force or (selected.model, fp) != (self.selection.model, self.fp):
            self.manager.switch_model(selected.model.path if selected.model else None)
            self.translations.clear()
            self.sequence += 1
        self.models, self.selection, self.fp = models, selected, fp

    def _drop(self, identity):
        previous = self.translations.pop(identity, None)
        if previous and previous.state == "queued":
            self.manager.invalidate(previous.tag)

    def _reader(self, cid, *, wait_for_log=False):
        if cid not in self.tracker.scan():
            # The host can open a bound panel before its first log is created.
            if wait_for_log:
                return None
            if cid not in self.tracker.scan(force=True):
                raise ValueError("Unknown conversation")
        if cid not in self.readers:
            if len(self.readers) >= 4:
                _, old = self.readers.popitem(last=False)
                for identity in old.blocks:
                    self._drop(identity)
            self.readers[cid] = TranscriptReader(self.tracker.brain_dir, cid)
        self.readers.move_to_end(cid)
        reader = self.readers[cid]
        previous = reader.blocks
        for block in reader.poll():
            translation = self.translations.get(block.id)
            if translation and translation.tag.rev != block.rev:
                self._drop(block.id)
        if previous is not reader.blocks:
            for identity in previous:
                self._drop(identity)
        return reader

    def _schedule(self, item):
        for part, key in zip(item.parts, item.keys):
            if key is None or key in item.results or key in item.submitted:
                continue
            if not self.manager.submit(key, part.masked, part.mapping, item.tag, explicit=item.explicit):
                break
            item.submitted.add(key)

    def _start(self, block, beam, *, explicit=False, force=False):
        incomplete = block.truncated or block.pending_full
        provisional = block.status != "DONE" or incomplete
        if explicit:
            if block.status not in ("DONE", "ERROR", "CANCELED") or (incomplete and not force):
                return "stale"
        elif provisional:
            return "stale"
        existing = self.translations.get(block.id)
        if existing and not force and (not explicit or existing.requested_beam == beam):
            if existing.state == "queued":
                if explicit and not existing.explicit:
                    existing.explicit = True
                    existing.submitted.clear()
                    self._schedule(existing)
                return "accepted"
            if existing.state == "done" or not explicit:
                return "cached" if existing.zh is not None else "busy"
        if not self.fp:
            return "busy"
        if sum(t.state == "queued" for t in self.translations.values()) >= (64 if explicit else 56):
            return "busy"
        self._drop(block.id)
        parts = segment(block.en)
        keys = [None if p.skip_inference else cache_key(p.masked, self.fp, beam) for p in parts]
        item = Translation(Tag(self.manager.model_generation, block.id, block.rev), parts, keys,
                           explicit, beam, provisional=provisional, forced=force)
        self.translations[block.id] = item
        if not force:
            for key in dict.fromkeys(keys):
                if key and (result := self.cache.get(key)):
                    item.results[key] = result
        item.finish()
        if item.zh is not None:
            self.sequence += 1
            return "cached"
        self._schedule(item)
        return "accepted"

    def tick(self):
        now = time.monotonic()
        for key, view in list(self.views.items()):
            if now - view.touched > 600:
                del self.views[key]
        if self.scan and self.scan.done():
            self._update_model(self.scan.result())
            self.scan = None
        if now >= self.next_scan and not self.scan:
            self.scan = self.scanner.submit(self._discover, self.settings["modelSelection"])
            self.next_scan = now + 2
        while not self.manager.completed.empty():
            completion = self.manager.completed.get_nowait()
            result = completion.result
            stored = False
            for tag in completion.tags:
                item = self.translations.get(tag.block_id)
                key = completion.key
                if not item or tag != item.tag or key not in item.submitted or item.state != "queued":
                    continue
                item.submitted.remove(key)
                source = item.parts[item.keys.index(key)].masked
                if result.get("error") or not verify_placeholders(source, result["masked_zh"]):
                    item.state = "error"
                    self.manager.invalidate(tag)
                else:
                    if not stored:
                        self.cache.put(key, result, provisional=item.provisional)
                        # A deduplicated result may also have a stable DONE waiter.
                        stored = not item.provisional
                    item.results[key] = result
                    item.finish()
                self.sequence += 1
        queued = [item for item in self.translations.values() if item.state == "queued"]
        for item in sorted(queued, key=lambda t: not t.explicit):
            self._schedule(item)

    def _public(self):
        return {"settingsRevision": self.settings["revision"], "settings": self.settings,
                "models": [m.public() for m in self.models[:100]],
                "activeModel": self.selection.public(), "modelGeneration": self.manager.model_generation}

    def open(self, args):
        requested = args.get("conversation_id")
        cid = requested or self.tracker.latest_top()
        settings = dict(self.settings)
        if "mode" in args:
            settings["displayMode"] = args["mode"]
        worker = self.manager.status()
        return {"serverVersion": VERSION, "cid": cid, "suggestedCid": cid, "bound": bool(requested),
                "settings": {k: v for k, v in settings.items() if k != "modelSelection"},
                "activeModel": self.selection.public(),
                "worker": {"state": worker["state"], "rssMiB": worker["rssMiB"]}}

    def conversations(self, args):
        offset = int(args.get("cursor", "0"))
        if offset < 0:
            raise ValueError("Invalid cursor")
        limit = args.get("limit", 25)
        query = args.get("query", "").casefold()
        matches = []
        for row in self.tracker.scan().values():
            if row.is_refine_task or (row.is_subagent and not args.get("includeSubagents")):
                continue
            if query and query not in (row.cid + " " + row.describe()["title"]).casefold():
                continue
            matches.append(row)
        page = [row.describe() for row in matches[offset:offset + limit]]
        cursor = str(offset + limit) if offset + limit < len(matches) else None
        return {"conversations": page, "cursor": cursor, "hasMore": cursor is not None,
                "suggestedCid": self.tracker.latest_top()}

    def _change(self, cid, block):
        refined = self.cache.get_refined(cid, block.id, block.rev)
        item = self.translations.get(block.id)
        change = {
            "op": "upsert", "id": block.id, "rev": block.rev, "step": block.step_index,
            "createdAt": block.created_at, "status": block.status, "model": block.model,
            "truncated": block.truncated, "pendingFull": block.pending_full, "en": block.en,
            "zh": item.zh if item else None, "state": item.state if item else "idle",
            "beamUsed": item.beam if item else None, "fallbacks": item.fallbacks if item else 0,
            "ms": round(item.ms, 2) if item else 0,
        }
        if refined and not (item and item.forced and item.state == "queued"):
            change.update(zh=refined["zh"], state="refined", refinedBy=refined["sourceTag"],
                          fallbacks=0, beamUsed=None, ms=0)
        return change

    def save_refined(self, args):
        cid, block_id, rev, zh = (args[key] for key in ("cid", "block_id", "rev", "zh"))
        if not zh.strip():
            raise ValueError("The Chinese translation cannot be blank")
        reader = self._reader(cid)
        # A new background host may not have polled this long transcript yet.
        while block_id not in reader.blocks and reader.has_more:
            offset = reader.tail.committed_offset
            reader = self._reader(cid)
            if reader.tail.committed_offset <= offset:
                break
        block = reader.blocks.get(block_id)
        if not block or block.id != block_id:
            raise ValueError("Unknown block_id for this conversation")
        if block.rev != rev:
            raise ValueError("Stale block revision. Refresh the original before saving.")
        item = self.translations.get(block_id)
        nmt_zh = item.zh if item and item.tag.rev == rev else None
        if nmt_zh is None and self.fp:
            # Another MCP process may already have cached a complete NMT result.
            pieces = []
            for part in segment(block.en):
                if part.skip_inference:
                    pieces.append(part.render())
                    continue
                cached = self.cache.get(cache_key(part.masked, self.fp, self.settings["beamMode"]))
                if not cached:
                    break
                pieces.append(part.render(cached["masked_zh"]))
            else:
                nmt_zh = "".join(pieces)
        refined = self.cache.save_refined(
            cid, block_id, rev, block.en, nmt_zh, zh, domain_tag(block.en),
            source_tag=args.get("source_tag", "ai-refine"),
            save_for_finetune=args.get("save_for_finetune", True),
        )
        self.sequence += 1
        return {"saved": True, "cid": cid, "block_id": block_id, "rev": rev,
                "sourceTag": refined["sourceTag"], "feedbackCount": self.cache.feedback_count(),
                "codeSpanWarning": _fence_count(block.en) != _fence_count(zh)}

    def poll(self, args):
        view = self.views.setdefault(args["viewId"], View())
        view.touched = time.monotonic()
        follow = args.get("follow", self.settings["autoFollow"])
        cid = view.resolve_cid(self.tracker, args.get("cid"), follow)
        reader = self._reader(cid, wait_for_log=True) if cid else None
        generation = reader.tail.generation if reader else 0
        offset = reader.tail.committed_offset if reader else 0
        reset = (cid != view.cid or generation != view.generation or not view.cursor
                 or args.get("cursor") != view.cursor)
        blocks = reader.blocks if reader else {}
        removed = [{"op": "remove", "id": i, "rev": old[0]} for i, old in view.seen.items()
                   if cid == view.cid and i not in blocks]
        if reset:
            view.seen.clear()
        view.cid, view.generation = cid, generation
        ids = list(blocks)
        end = len(ids)
        if args.get("before") in blocks:
            end = ids.index(args["before"])
        start = max(0, end - args.get("limit", 24))
        window = ids[start:end]
        refinement_version = self.cache.refinement_version()
        if self.settings["autoTranslate"]:
            for identity in reversed(window):
                block = blocks[identity]
                if not self.cache.get_refined(cid, identity, block.rev):
                    self._start(block, self.settings["beamMode"])
        worker = self.manager.status()
        catching_up = bool(reader and reader.has_more)
        next_poll_ms = 300 if worker["state"] in ("starting", "busy") else 900
        if catching_up or (reader and reader.has_pending_full):
            next_poll_ms = 200
        data = {**self._public(), "cid": cid, "reset": reset, "hasOlder": bool(start),
                "suggestedActive": self.tracker.active_other(cid),
                "catchingUp": catching_up, "hasMore": bool(start or catching_up),
                "worker": worker, "server": {"rssMiB": get_process_memory().rss_mib, **self.cache.stats()},
                "nextPollMs": next_poll_ms}
        # Reserve room for the cursor, JSON-RPC envelope and tool content.
        budget = 256 * 1024 - len(_encode(data)) - 2048
        changes = []
        for removal in removed:
            cost = len(_encode(removal)) + 1
            if cost > budget:
                break
            changes.append(removal)
            budget -= cost
            view.seen.pop(removal["id"], None)
        upserts = []
        before = window[0] if window else None
        # Completions on pages previously fetched with "before" remain visible
        # even after the view resumes polling the latest page.
        watch = dict.fromkeys(reversed(window))
        for identity, signature in view.seen.items():
            if identity in blocks and (signature[2] == "queued" or refinement_version != view.refinement_version):
                watch[identity] = None
        for index, identity in enumerate(watch):
            change = self._change(cid, blocks[identity])
            signature = (change["rev"], change["status"], change["state"], change["pendingFull"],
                         change["zh"], change["beamUsed"], change["ms"], change.get("refinedBy"))
            if signature == view.seen.get(identity):
                continue
            cost = len(_encode(change)) + 1
            if cost > budget:
                if upserts or changes:
                    if index < len(window):
                        # Only the first len(window) entries belong to this page.
                        before = window[-index] if index else None
                        data["hasOlder"] = data["hasMore"] = True
                    break
                # Clip only the wire preview. The reader and cache retain exact text.
                for key in ("en", "zh"):
                    if change[key]:
                        change[key] = change[key][:max(0, (budget - 2048) // 12)]
                change["previewTruncated"] = True
                cost = len(_encode(change)) + 1
                if cost > budget:
                    break
            upserts.append(change)
            view.seen[identity] = signature
            budget -= cost
        else:
            view.refinement_version = refinement_version
        token = f"{cid}|{generation}|{offset}|{self.sequence}|{self.manager.model_generation}|{len(view.seen)}"
        view.cursor = hashlib.sha256(token.encode()).hexdigest()[:32]
        data.update(cursor=view.cursor, changes=changes + upserts[::-1], before=before)
        return data

    def translate(self, args):
        reader = self._reader(args["cid"])
        counts = {"accepted": 0, "cached": 0, "stale": 0, "busy": 0, "results": []}
        for request in args["blocks"]:
            block = reader.blocks.get(request["id"])
            if not block or block.rev != request["rev"]:
                counts["stale"] += 1
                continue
            force = args.get("force", False)
            if not force and self.cache.get_refined(reader.cid, block.id, block.rev):
                outcome = "cached"
            else:
                outcome = self._start(block, args.get("beam", self.settings["beamMode"]),
                                      explicit=True, force=force)
            if force and outcome in ("accepted", "cached"):
                self.cache.clear_refined(reader.cid, block.id, block.rev)
                self.sequence += 1
            counts[outcome] += 1
            if outcome == "cached":
                counts["results"].append(self._change(reader.cid, block))
        return counts

    def update_settings(self, args):
        previous = self.settings
        self.settings = self.store.update(args["patch"], args.get("expectedRevision"))
        self.manager.set_idle_timeout(self.settings["idleTimeoutSec"])
        if previous["modelSelection"] != self.settings["modelSelection"]:
            self.scan = None
            self._update_model(self._discover(self.settings["modelSelection"]), force=True)
        elif previous["beamMode"] != self.settings["beamMode"]:
            for identity in list(self.translations):
                self._drop(identity)
            self.sequence += 1
        elif previous["autoTranslate"] and not self.settings["autoTranslate"]:
            for identity, item in list(self.translations.items()):
                if item.state == "queued" and not item.explicit:
                    self._drop(identity)
            self.sequence += 1
        return self._public()

    def unload(self, args):
        worker = self.manager.unload()
        for identity, item in list(self.translations.items()):
            if item.state == "queued":
                del self.translations[identity]
        self.sequence += 1
        return {"worker": worker}

    def call(self, params):
        name = params.get("name")
        tool = next((t for t in TOOLS if t["name"] == name), None)
        if not tool:
            raise ValueError("Unknown tool")
        args = params.get("arguments", {})
        _validate(args, tool["inputSchema"])
        handlers = {"open_cot_translator": self.open, "cot_conversations": self.conversations,
                    "cot_poll": self.poll, "cot_translate": self.translate,
                    "cot_save_refined": self.save_refined,
                    "cot_settings": self.update_settings, "cot_unload": self.unload}
        payload = handlers[name](args)
        text = "已打开离线思维链翻译面板。" if name == "open_cot_translator" else "OK"
        return {"content": [{"type": "text", "text": text}], "structuredContent": payload}

    def close(self):
        self.manager.close()
        self.scanner.shutdown(wait=True, cancel_futures=True)
        self.cache.close()


def _error(request_id, code, message, data=None):
    error = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _ok(request_id, result):
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


class Transport:
    """Control messages stay responsive while the app thread reads files or changes model."""

    def __init__(self, app):
        self.app = app
        self.protocol = None
        self.output_lock = threading.Lock()
        self.pending_lock = threading.Lock()
        self.pending = {}
        self.requests = queue.Queue(maxsize=64)
        self.broken = threading.Event()

    def write(self, response):
        try:
            with self.output_lock:
                sys.stdout.buffer.write(_encode(response) + b"\n")
                sys.stdout.buffer.flush()
        except OSError:
            self.broken.set()

    def _control(self, request_id, method, params):
        if method == "initialize":
            requested = params.get("protocolVersion")
            self.protocol = requested if requested in PROTOCOLS else PROTOCOLS[-1]
            return _ok(request_id, {"protocolVersion": self.protocol,
                                    "capabilities": {"tools": {}, "resources": {}},
                                    "serverInfo": {"name": "cot-translator", "version": VERSION}})
        if method == "ping":
            return _ok(request_id, {})
        if method == "tools/list":
            return _ok(request_id, {"tools": TOOLS})
        if method == "resources/list":
            return _ok(request_id, {"resources": [RESOURCE]})
        if method == "resources/templates/list":
            return _ok(request_id, {"resourceTemplates": []})
        if method not in ("resources/read", "tools/call"):
            return _error(request_id, -32601, "Method not found")
        return None

    def _accept(self, request, reply):
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
            reply(_error(None, -32600, "Invalid request"))
            return
        request_id = request.get("id")
        method = request["method"]
        params = request.get("params", {})
        if "id" not in request:
            if method == "notifications/cancelled" and isinstance(params, dict):
                target = params.get("requestId")
                if type(target) in (int, str):
                    with self.pending_lock:
                        if target in self.pending:
                            self.pending[target].set()
            reply(None)
            return
        if type(request_id) not in (int, str):
            reply(_error(None, -32600, "Invalid request id"))
            return
        if not isinstance(params, dict):
            reply(_error(request_id, -32602, "Expected object params"))
            return
        result = self._control(request_id, method, params)
        if result is not None:
            reply(result)
            return
        cancelled = threading.Event()
        with self.pending_lock:
            if request_id in self.pending:
                reply(_error(request_id, -32600, "Duplicate in-flight id"))
                return
            self.pending[request_id] = cancelled
        try:
            self.requests.put_nowait((request_id, method, params, cancelled, reply))
        except queue.Full:
            with self.pending_lock:
                del self.pending[request_id]
            reply(_error(request_id, -32000, "Server busy"))

    def _dispatch(self, message):
        if not isinstance(message, list):
            self._accept(message, lambda value: self.write(value) if value is not None else None)
            return
        if self.protocol != "2025-03-26" or not message:
            self.write(_error(None, -32600, "Batch unavailable"))
            return
        replies = []
        remaining = len(message)
        lock = threading.Lock()

        def finish(value):
            nonlocal remaining
            with lock:
                if value is not None:
                    replies.append(value)
                remaining -= 1
                if not remaining and replies:
                    self.write(replies)

        for request in message:
            self._accept(request, finish)

    def _input(self):
        try:
            for line in sys.stdin.buffer:
                if self.broken.is_set():
                    break
                if not line.strip():
                    continue
                try:
                    message = json.loads(line.decode("utf-8"))
                except (ValueError, RecursionError):
                    self.write(_error(None, -32700, "Parse error"))
                    continue
                self._dispatch(message)
        except OSError:
            pass
        finally:
            self.requests.put(None)

    def _resource(self, params):
        if params.get("uri") != URI:
            raise ValueError("Unknown resource URI")
        html = PANEL
        for path in (os.environ.get("COT_APP_HTML"), self.app.html):
            if path:
                try:
                    html = Path(path).read_text(encoding="utf-8")
                    break
                except FileNotFoundError:
                    continue
        return {"contents": [{"uri": URI, "mimeType": MIME, "text": html, "_meta": RESOURCE["_meta"]}]}

    def _execute(self, task):
        request_id, method, params, cancelled, reply = task
        try:
            if not cancelled.is_set():
                result = self._resource(params) if method == "resources/read" else self.app.call(params)
                response = _ok(request_id, result)
        except RevisionConflict as exc:
            response = _error(request_id, -32001, str(exc), {"settingsRevision": exc.revision})
        except ValueError as exc:
            response = _error(request_id, -32602, str(exc)[:160])
        except Exception as exc:
            print(f"MCP request failed ({type(exc).__name__})", file=sys.stderr, flush=True)
            response = _error(request_id, -32603, "Internal error")
        finally:
            with self.pending_lock:
                del self.pending[request_id]
        if cancelled.is_set():
            response = _error(request_id, -32800, "Request cancelled")
        reply(response)

    def run(self):
        threading.Thread(target=self._input, name="mcp-input", daemon=True).start()
        try:
            while not self.broken.is_set():
                try:
                    task = self.requests.get(timeout=0.1)
                except queue.Empty:
                    self.app.tick()
                    continue
                if task is None:
                    break
                self.app.tick()
                self._execute(task)
        finally:
            self.app.close()
        if self.broken.is_set():
            # The reader may still be blocked on a pipe owned by the host.
            os._exit(0)


def main():
    parser = argparse.ArgumentParser(description="Antigravity offline CoT translator")
    parser.add_argument("--data-dir", type=Path, default=Path.home() / ".cot-translator")
    parser.add_argument("--models-dir", type=Path, default=Path("models"))
    parser.add_argument("--brain-dir", type=Path, default=DEFAULT_BRAIN_DIR)
    parser.add_argument("--html", type=Path)
    parser.add_argument("--intra-threads", type=int, default=4)
    args = parser.parse_args()
    if args.intra_threads < 1:
        parser.error("--intra-threads must be positive")
    Transport(App(args)).run()


if __name__ == "__main__":
    main()
