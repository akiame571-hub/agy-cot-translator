"""Offline conversation discovery and revision-safe, short-lived transcript reads."""

from __future__ import annotations

import bisect
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from .win32_native import get_file_identity, open_shared_read

DEFAULT_BRAIN_DIR = Path.home() / ".gemini" / "antigravity" / "brain"
REFINE_TASK_MARKER = "[COT_REFINE_TASK]"
_WINDOW = 1024
_TRUNCATION = re.compile(
    r"\n?<truncated \d+ bytes>\n?|\s*(?:\.{3}|…)?\[?<?(?:truncated|omitted)[^\]\n>]*[>\]](?:\.{3}|…)?\s*",
    re.I,
)


def _paths(logs: Path):
    for stem in ("transcript", "transcript_full"):
        path = logs / (stem + ".jsonl")
        if path.is_file():
            return (path,)
    for stem in ("transcript_full", "transcript"):
        chunks = []
        for path in (logs / "chunks" / stem).glob("*.jsonl"):
            match = re.search(r"\d+$", path.stem)
            if match:
                chunks.append((int(match[0]), path))
        if chunks:
            ordered = sorted(chunks)
            first = ordered[0][0]
            if first > 1 or (first == 1 and ordered[0][1].stem == "00000001"):
                return ()
            contiguous = []
            for index, path in ordered:
                if index != first + len(contiguous):
                    break
                contiguous.append(path)
            return tuple(contiguous)
    return ()


class _Stream:
    """One logical file over adjacent chunks. At most one OS file open at a time."""

    def __init__(self, paths):
        self.paths = paths
        self.current = None
        self.file = None
        self.starts = [0]
        self.mtime = 0
        for path in paths:
            stat = path.stat()
            self.starts.append(self.starts[-1] + stat.st_size)
            self.mtime = max(self.mtime, stat.st_mtime_ns)
        self.size = self.starts[-1]
        self.offset = 0

    def __enter__(self):
        self._open(0)
        try:
            self.identity = get_file_identity(self.file)
            if len(self.paths) == 1:
                stat = os.fstat(self.file.fileno())
                self.size = self.starts[-1] = stat.st_size
                self.mtime = stat.st_mtime_ns
            return self
        except BaseException:
            self.file.close()
            raise

    def __exit__(self, *args):
        self.file.close()

    def _open(self, index):
        if index != self.current:
            if self.file:
                self.file.close()
            self.file = open_shared_read(self.paths[index])
            self.current = index

    def seek(self, offset):
        self.offset = offset
        index = min(len(self.paths) - 1, bisect.bisect_right(self.starts, offset) - 1)
        self._open(index)
        self.file.seek(offset - self.starts[index])

    def read(self, count, *, line=False):
        data = bytearray()
        while self.offset < self.size and len(data) < count:
            index = bisect.bisect_right(self.starts, self.offset) - 1
            if self.current != index:
                self._open(index)
                self.file.seek(self.offset - self.starts[index])
            size = min(count - len(data), self.starts[index + 1] - self.offset)
            chunk = self.file.readline(size) if line else self.file.read(size)
            if not chunk:
                break
            data.extend(chunk)
            self.offset += len(chunk)
            if line and chunk.endswith(b"\n"):
                break
        return bytes(data)

    def readline(self):
        return self.read(self.size - self.offset, line=True)

    def digest(self, start, end):
        self.seek(start)
        return hashlib.sha256(self.read(end - start)).digest()


@dataclass
class Tail:
    file_identity: tuple | None = None
    committed_offset: int = 0
    line_count: int = 0
    prefix_hash: bytes = b""
    pre_offset_window_hash: bytes = b""
    file_size: int = 0
    generation: int = 0
    mtime: int = 0
    path: Path | None = None

    def _hashes(self, stream):
        end = self.committed_offset
        return (stream.digest(0, min(_WINDOW, end)), stream.digest(max(0, end - _WINDOW), end))

    def prepare(self, stream):
        if self.file_identity is not None and (
            self.path != stream.paths[0] or self.file_identity != stream.identity
            or stream.size < self.committed_offset or stream.size < self.file_size
            or (stream.size == self.file_size and self.mtime != stream.mtime)
            or self._hashes(stream) != (self.prefix_hash, self.pre_offset_window_hash)
        ):
            self.generation += 1
            self.line_count = self.committed_offset = 0
            reset = True
        else:
            reset = False
        self.path = stream.paths[0]
        self.file_identity = stream.identity
        stream.seek(self.committed_offset)
        return reset

    def finish(self, stream):
        self.file_size = stream.size
        self.mtime = stream.mtime
        self.prefix_hash, self.pre_offset_window_hash = self._hashes(stream)

    def lines(self, stream, limit):
        stream.seek(self.committed_offset)
        for _ in range(limit):
            raw = stream.readline()
            if not raw.endswith(b"\n"):
                break
            self.line_count += 1
            self.committed_offset = stream.offset
            yield self.line_count, raw


def _record(raw):
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return obj
    except (ValueError, UnicodeError, RecursionError):
        pass
    return {}


def _event(record):
    return tuple(str(record.get(key, "")) for key in ("step_index", "created_at", "type", "source"))


def _hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def _matches(compact, full):
    if not isinstance(full, str) or not full or full == compact:
        return False
    marker = _TRUNCATION.search(compact)
    if marker:
        prefix, suffix = compact[:marker.start()], compact[marker.end():]
        return bool(prefix or suffix) and full.startswith(prefix) and full.endswith(suffix)
    for marker in ("...", "…"):
        if marker in compact:
            prefix, suffix = compact.split(marker, 1)
            return bool(prefix or suffix) and full.startswith(prefix) and full.endswith(suffix)
    return full.startswith(compact) and len(full) > len(compact)


class _FullIndex:
    """Sparse offsets refer to physical lines, including blank and malformed records."""

    def __init__(self):
        self.tail = Tail()
        self.offsets = {0: 0}

    def prepare(self, stream):
        if self.tail.prepare(stream):
            self.offsets = {0: 0}

    def resolve(self, stream, pending, *, one_shot=False):
        line = pending.line
        end = line + 4
        remaining = max(0, end - self.tail.line_count)
        # Live readers can catch up over several polls. A save-only reader gets
        # one chance to correlate this block, including deep in a long log.
        for number, _ in self.tail.lines(stream, remaining if one_shot else min(2048, remaining)):
            if number % 64 == 0:
                self.offsets[number] = self.tail.committed_offset
        if self.tail.line_count < line - 4:
            return None
        start = max(0, line - 5) // 64 * 64
        stream.seek(self.offsets[start])
        candidates = []
        for number in range(start + 1, min(end, self.tail.line_count) + 1):
            raw = stream.readline()
            if abs(number - line) > 4:
                continue
            record = _record(raw)
            full = record.get("thinking")
            if _event(record) == pending.event and _matches(pending.compact, full):
                if number == line:
                    return full
                candidates.append(full)
        if len(candidates) == 1:
            return candidates[0]
        return None


@dataclass
class Block:
    id: str
    rev: str
    step_index: int | str | None
    created_at: str
    status: str
    model: str
    en: str
    truncated: bool
    pending_full: bool
    source_end_offset: int


@dataclass
class _Pending:
    line: int
    event: tuple
    compact: str
    retry_at: float = 0
    delay: float = 0.1


class TranscriptReader:
    def __init__(self, brain_dir: Path, cid: str):
        self.cid = cid
        self.logs = brain_dir / cid / ".system_generated" / "logs"
        self.tail = Tail()
        self._clear()

    def _clear(self):
        self.blocks = {}
        self._occurrences = {}
        self._pending = {}
        self._full = _FullIndex()
        self.title = ""
        self.has_more = False

    @property
    def has_pending_full(self):
        return bool(self._pending)

    def file_size(self) -> int:
        """Sample the current logical stream, including any unconsumed chunks."""
        return sum(path.stat().st_size for path in _paths(self.logs))

    def poll(self, limit=512, *, target_id: str | None = None):
        paths = _paths(self.logs)
        if not paths:
            if self.tail.file_identity is not None:
                self.tail = Tail(generation=self.tail.generation + 1)
                self._clear()
            return []
        changes = {}
        try:
            with _Stream(paths) as stream:
                if self.tail.prepare(stream):
                    self._clear()
                for line, raw in self.tail.lines(stream, limit):
                    record = _record(raw)
                    if not self.title:
                        self.title = _title(record)
                    thinking = record.get("thinking")
                    if not isinstance(thinking, str) or not thinking.strip():
                        continue
                    event = _event(record)
                    occurrence = self._occurrences.get(event, 0)
                    self._occurrences[event] = occurrence + 1
                    identity = _hash("|".join((self.cid, *event, str(occurrence))))
                    if target_id is not None and identity != target_id:
                        continue
                    fields = record.get("truncated_fields")
                    truncated = isinstance(fields, (list, dict, str)) and "thinking" in fields
                    block = Block(identity, _hash(thinking), record.get("step_index"), event[1],
                                  str(record.get("status", "IN_PROGRESS")), str(record.get("model", "")),
                                  thinking, truncated, truncated, self.tail.committed_offset)
                    self.blocks[identity] = changes[identity] = block
                    if truncated:
                        self._pending[identity] = _Pending(line, event, thinking)
                self.tail.finish(stream)
                self.has_more = self.tail.committed_offset < stream.size
                if self.has_more:
                    stream.seek(self.tail.committed_offset)
                    self.has_more = stream.readline().endswith(b"\n")
            if self._pending:
                self._resolve(changes, one_shot=target_id is not None)
        except OSError:
            # The writer may rotate the stream between enumeration and open.
            self.has_more = True
        return list(changes.values())

    def _resolve(self, changes, *, one_shot=False):
        path = self.logs / "transcript_full.jsonl"
        if not path.is_file() or self.tail.path == path:
            return
        now = time.monotonic()
        with _Stream((path,)) as stream:
            changed = self._full.tail.file_size != stream.size or self._full.tail.mtime != stream.mtime
            self._full.prepare(stream)
            attempts = 0
            for identity, pending in list(self._pending.items()):
                if not changed and pending.retry_at > now:
                    continue
                text = self._full.resolve(stream, pending, one_shot=one_shot)
                if text is not None:
                    block = self.blocks[identity]
                    block.en, block.rev = text, _hash(text)
                    block.pending_full = block.truncated = False
                    changes[identity] = block
                    del self._pending[identity]
                else:
                    pending.retry_at = now + pending.delay
                    pending.delay = min(pending.delay * 2, 4)
                attempts += 1
                if attempts == 32:
                    break
            self._full.tail.finish(stream)


def _title(record):
    if record.get("type") != "USER_INPUT" or not isinstance(record.get("content"), str):
        return ""
    text = record["content"]
    request = re.search(r"<USER_REQUEST>(.*?)</USER_REQUEST>", text, re.S)
    return " ".join((request[1] if request else text).split())[:96]


def _parents(folder, parents):
    for path in (folder / ".system_generated" / "subagents").glob("*.json"):
        try:
            with open_shared_read(path) as stream:
                info = _record(stream.read(1024 * 1024))
            cid = (info.get("conversationId") or info.get("conversation_id") or info.get("cid")
                   or info.get("child_cid") or info.get("childCid"))
            if isinstance(cid, str) and cid:
                parents[cid] = folder.name
        except OSError:
            continue


class ConversationService:
    def __init__(self):
        self.expires = 0
        self.data = None

    @staticmethod
    def _post(method: str, body: dict, timeout: float) -> dict:
        import http.client

        address = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").removeprefix("http://")
        token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
        match = re.fullmatch(r"(?:127\.0\.0\.1|localhost|\[::1\]):([0-9]{1,5})", address)
        if not token or not match or not 1 <= int(match[1]) <= 65535:
            raise ConnectionError("Local conversation service unavailable")
        # Direct connection only. Never forward the CSRF header through a proxy or redirect.
        conn = http.client.HTTPConnection(address, timeout=timeout)
        try:
            conn.request("POST", "/product.v1.ConversationService/" + method,
                         json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode(),
                         {"Content-Type": "application/json", "Connect-Protocol-Version": "1",
                          "x-antigravity-csrf-token": token})
            response = conn.getresponse()
            if response.status != 200:
                raise OSError("Conversation service request failed")
            data = json.loads(response.read(4 * 1024 * 1024))
            if not isinstance(data, dict):
                raise ValueError("Invalid conversation service response")
            return data
        except (http.client.HTTPException, ValueError, RecursionError) as exc:
            raise OSError("Invalid conversation service response") from exc
        finally:
            conn.close()

    def get_conversation(self, cid: str) -> dict | None:
        try:
            return self._post("GetConversation", {"conversationId": cid}, 2.0)
        except OSError:
            return None

    def create_conversation(self, prompt_text: str, *, title: str | None = None,
                            project_id: str | None = None, environment_id: str | None = None,
                            tags: list[str] | None = None, model: str | None = None) -> dict:
        body = {"prompt": [{"text": prompt_text}]}
        for key, value in (("title", title), ("tags", tags), ("model", model)):
            if value is not None:
                body[key] = value
        if isinstance(project_id, str) and project_id.strip() and project_id.strip() != "outside-of-project":
            body["projectId"] = project_id.strip()
            if isinstance(environment_id, str) and environment_id.strip():
                body["environmentId"] = environment_id.strip()
        # A timeout can mean the conversation was created. Never retry this RPC.
        return self._post("CreateConversation", body, 5.0)

    def get(self):
        """Return None when offline, distinct from an empty successful listing."""
        if time.monotonic() < self.expires:
            return self.data
        self.expires = time.monotonic() + 4
        self.data = None
        try:
            data = self._post("ListConversations", {"pageSize": 100}, 0.4)
            rows = data.get("conversations", [])
            if isinstance(rows, dict):
                rows = [dict(row, conversationId=cid) for cid, row in rows.items()]
            self.data = {}
            for row in rows:
                cid = row.get("conversationId") or row.get("id")
                if cid:
                    self.data[cid] = row
        except (OSError, ValueError, TypeError, AttributeError):
            self.data = None
        return self.data


@dataclass
class Conversation:
    cid: str
    paths: tuple
    updated: int
    is_subagent: bool = False
    run_state: str = ""
    title: str = ""
    summary: str = ""
    count: int | None = None
    is_refine_task: bool = False

    def inspect_first_input(self):
        # Detect helpers before sorting or making suggestions, even when
        # ConversationService has already supplied a title.
        with _Stream(self.paths) as stream:
            while raw := stream.readline():
                if b"USER_INPUT" not in raw:
                    continue
                record = _record(raw)
                if record.get("type") == "USER_INPUT":
                    self.is_refine_task = REFINE_TASK_MARKER in str(record.get("content", ""))
                    self.title = _title(record)
                    break

    def describe(self):
        if self.count is None:
            count = 0
            try:
                with _Stream(self.paths) as stream:
                    while raw := stream.readline():
                        if not raw.endswith(b"\n"):
                            break
                        if b'"thinking"' not in raw and (self.title or b"USER_INPUT" not in raw):
                            continue
                        record = _record(raw)
                        if not self.title:
                            self.title = _title(record)
                        text = record.get("thinking")
                        if isinstance(text, str) and text.strip():
                            count += 1
                self.count = count
            except OSError:
                pass
        return {"cid": self.cid, "title": self.title or self.summary or self.cid,
                "updatedAt": self.updated // 1_000_000, "thinkingCount": self.count or 0,
                "isSubagent": self.is_subagent, "runState": self.run_state}


class ConversationTracker:
    def __init__(self, brain_dir=DEFAULT_BRAIN_DIR):
        self.brain_dir = brain_dir
        self.parents = {}
        self.conversations = {}
        self.service = ConversationService()
        self.service_online = False
        self.next_scan = 0
        # Only the legacy, single-consumer suggest() API uses these fields.
        self.current = self.candidate = None
        self.candidate_since = 0

    def scan(self, *, force=False):
        if not force and time.monotonic() < self.next_scan:
            return self.conversations
        self.next_scan = time.monotonic() + 1
        self.parents = {}
        rows = {}
        enriched = self.service.get()
        self.service_online = enriched is not None
        try:
            folders = list(self.brain_dir.iterdir())
        except OSError:
            folders = []
        for folder in folders:
            if folder.name == "tempmediaStorage" or not folder.is_dir():
                continue
            _parents(folder, self.parents)
            paths = _paths(folder / ".system_generated" / "logs")
            if not paths:
                continue
            cid = folder.name
            try:
                updated = max(path.stat().st_mtime_ns for path in paths)
            except OSError:
                continue
            old = self.conversations.get(cid)
            row = old if old and old.updated == updated and old.paths == paths else Conversation(cid, paths, updated)
            if row is not old:
                try:
                    row.inspect_first_input()
                except OSError:
                    continue
            extra = enriched.get(cid, {}) if enriched else {}
            annotations = extra.get("annotations")
            state = extra.get("state")
            if not isinstance(annotations, dict):
                annotations = {}
            if not isinstance(state, dict):
                state = {}
            row.run_state = str(state.get("runState") or extra.get("runState") or "")
            row.summary = str(state.get("summary") or extra.get("summary") or "")[:96]
            row.title = str(annotations.get("title") or extra.get("title") or row.title)[:96]
            rows[cid] = row
        for row in rows.values():
            row.is_subagent = row.is_refine_task or row.cid in self.parents
        self.conversations = dict(sorted(rows.items(), key=lambda item: (-item[1].updated, item[0])))
        return self.conversations

    def latest_top(self) -> str | None:
        """Prefer the most recently updated running parent, then the newest parent."""
        latest = None
        for row in self.scan().values():
            if row.is_subagent:
                continue
            if row.run_state == "RUN_STATE_RUNNING":
                return row.cid
            if latest is None:
                latest = row.cid
        return latest

    def active_other(self, current_cid: str | None) -> dict | None:
        rows = self.scan()
        current = rows.get(current_cid)
        recent = None
        now = time.time_ns()
        for row in rows.values():
            if row.is_subagent or row.cid == current_cid:
                continue
            if row.run_state == "RUN_STATE_RUNNING":
                recent = row
                break
            if (not self.service_online and not row.run_state and current and recent is None
                    and row.updated > current.updated and 0 <= now - row.updated <= 60_000_000_000):
                recent = row
        if recent is None:
            return None
        title = recent.title or recent.summary or recent.describe()["title"]
        return {"cid": recent.cid, "title": title, "runState": recent.run_state}

    def suggest(self, pin=None, focus=None):
        """Compatibility helper for standalone callers. Panel selection belongs to each View."""
        rows = self.scan()
        for cid in (pin, focus):
            if cid in rows:
                self.current = cid
                self.candidate = None
                return cid
        best = self.latest_top()
        if not best:
            self.current = self.candidate = None
            return None
        now = time.monotonic()
        if self.current not in rows or rows[self.current].is_subagent or self.current == best:
            self.current = best
            self.candidate = None
        elif best != self.candidate:
            self.candidate, self.candidate_since = best, now
        elif now - self.candidate_since >= 1.5:
            self.current, self.candidate = best, None
        return self.current
