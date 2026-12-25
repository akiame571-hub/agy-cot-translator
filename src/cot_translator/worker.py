"""One isolated CPU translator. The parent must contain this PID before LOAD."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path


def _clean():
    if "torch" in sys.modules or "transformers" in sys.modules:
        raise RuntimeError("Training runtimes are forbidden in the CPU worker")


def _send(message):
    sys.stdout.buffer.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode() + b"\n")
    sys.stdout.buffer.flush()


def _read():
    line = sys.stdin.buffer.readline()
    return json.loads(line) if line else {"type": "shutdown"}


class Decoder:
    def __init__(self, model_dir: Path, intra_threads: int):
        if intra_threads < 1:
            raise ValueError("intra_threads must be positive")
        import ctranslate2

        self.engine = ctranslate2.Translator(
            str(model_dir), device="cpu", compute_type="int8",
            inter_threads=1, intra_threads=intra_threads,
        )
        import sentencepiece

        self.source = sentencepiece.SentencePieceProcessor(model_file=str(model_dir / "source.spm"))
        self.target = sentencepiece.SentencePieceProcessor(model_file=str(model_dir / "target.spm"))
        _clean()

    def encode(self, text):
        return self.source.encode(text, out_type=str) + ["</s>"]

    def predict(self, tokens, beam, max_pieces, max_decode):
        result = self.engine.translate_batch(
            [tokens], beam_size=beam, max_input_length=max_pieces,
            max_decoding_length=max_decode, return_end_token=True,
        )[0]
        if not result.hypotheses:
            return ""
        hypothesis = result.hypotheses[0]
        if not hypothesis or hypothesis[-1] != "</s>":
            return ""
        return self.target.decode([t for t in hypothesis[:-1] if t != "<pad>"])

    def translate(self, command):
        from .protect import PLACEHOLDER_RE, verify_placeholders
        from .runtime_text import BudgetPiece, split_for_piece_budget

        start = time.monotonic()
        masked = command["masked"]
        mapping = command.get("mapping", {})
        beam = command["beam_mode"]
        max_pieces = min(128, command.get("max_pieces", 128))
        max_decode = min(128, command.get("max_decode", 128))
        if beam not in (2, 4) or min(max_pieces, max_decode) < 1:
            raise ValueError("Invalid decoding options")
        tokens = self.encode(masked)
        if len(tokens) > max_pieces:
            parts = split_for_piece_budget(masked, mapping, lambda s: len(self.encode(s)), max_pieces)
        else:
            parts = [BudgetPiece(masked, mapping, "", {tag: tag for tag in mapping}, False)]
        output = []
        fallbacks = retries = 0
        beam_used = beam
        for part in parts:
            source, _, separator = part
            sub_tokens = tokens if source == masked else self.encode(source)
            translated = None
            if source.strip() and not part.too_long and len(sub_tokens) <= max_pieces:
                for attempt in ((2, 4) if beam == 2 else (4,)):
                    beam_used = max(attempt, beam_used)
                    retries += int(attempt != beam)
                    pred = self.predict(sub_tokens, attempt, max_pieces, max_decode)
                    if pred.strip() and verify_placeholders(source, pred):
                        translated = pred
                        break
            if translated is None:
                translated = source
                fallbacks += int(bool(source.strip()))
            output.append(PLACEHOLDER_RE.sub(lambda m: part.parent_tags[m[0]], translated))
            output.append(separator)
        _clean()
        return {
            "type": "result", "id": command["id"], "masked_zh": "".join(output),
            "beam_used": beam_used, "fallback": bool(fallbacks), "fallbacks": fallbacks,
            "retries": retries, "parts": len(parts), "input_pieces": len(tokens),
            "ms": round((time.monotonic() - start) * 1000, 2),
        }


class _Watchdog:
    def __init__(self, timeout):
        self.timeout = timeout
        self.condition = threading.Condition()
        self.deadline = time.monotonic() + timeout
        threading.Thread(target=self._watch, daemon=True).start()

    def busy(self, value):
        with self.condition:
            self.deadline = None if value else time.monotonic() + self.timeout
            self.condition.notify()

    def _watch(self):
        with self.condition:
            while True:
                if self.deadline is None:
                    self.condition.wait()
                else:
                    remaining = self.deadline - time.monotonic()
                    if remaining <= 0:
                        # The main thread can be blocked in ReadFile on an inherited pipe.
                        os._exit(0)
                    self.condition.wait(remaining)


def main():
    _clean()
    _send({"type": "hello", "pid": os.getpid(), "ppid": os.getppid()})
    command = _read()
    if command["type"] == "shutdown":
        return
    if command["type"] != "load":
        raise ValueError("Expected load after hello")
    from .win32_native import get_process_memory, limit_working_set

    limit_working_set(168)
    start = time.monotonic()
    decoder = Decoder(Path(command["model_dir"]), command.get("intra_threads", 4))
    _send({"type": "ready", "pid": os.getpid(), "compute_type": decoder.engine.compute_type,
           "load_ms": round((time.monotonic() - start) * 1000, 2), "memory": get_process_memory()})
    watchdog = _Watchdog(command.get("idle_timeout_sec", 90))
    while True:
        command = _read()
        if command["type"] == "shutdown":
            return
        if command["type"] != "translate":
            raise ValueError("Expected translate or shutdown")
        watchdog.busy(True)
        try:
            result = decoder.translate(command)
            result["memory"] = get_process_memory()
            _send(result)
        finally:
            watchdog.busy(False)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        _send({"type": "error", "error": type(exc).__name__, "message": str(exc)[:240]})
        sys.exit(1)
