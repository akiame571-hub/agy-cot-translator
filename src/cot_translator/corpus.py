"""Build a reproducible, masked pilot or full corpus from local thinking records."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import shutil
import uuid
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from .protect import PLACEHOLDER_RE, segment
from .replay_seed import replay_sentences
from .sanitize import SanitizationAudit
from .synthetic_terms import SYNTHETIC_DOMAINS, synthetic_term_sentences
from .transcript import _Stream

DEFAULT_BRAIN_DIR = Path.home() / ".gemini" / "antigravity" / "brain"
HOLDOUT_PREFIXES = (
    "ab44fa12",
    "3280324e",
    "76eedd1c",
    "d4acdc70",
    "2aebf7d4",
    "3b75f9a8",
    "cea4227a",
    "63eda0a3",
)
_DOMAINS = {
    "physics/3d": r"physics|collid\w*|mesh\w*|vertices|vertex|gravity|tunneling|bone\w*|rotation|rigid|shader\w*|3d|vrm|quaternion",
    "math/numerical": r"math\w*|numeric\w*|integral|gradient\w*|matrix|equation\w*|vector\w*|norm|solver\w*|coefficient\w*|probability|linear|derivative\w*",
    "systems/shell/ime": r"shell|powershell|terminal|windows|linux|process\w*|memory|kernel|pinyin|ime|cpu|gpu|ssh|command\w*|thread\w*|server\w*",
    "ui/docs": r"ui|ux|button\w*|page\w*|design|style\w*|layout|font\w*|diagram\w*|documentation|document\w*|markdown|css|html|panel\w*|browser",
    "swe/debug": r"debug\w*|exception\w*|error\w*|function\w*|bug\w*|test\w*|file\w*|code|script\w*|import\w*|variable\w*|class\w*|method\w*|implement\w*|api|log\w*",
}
_TAGS = {k: re.compile(r"\b(?:" + v + r")\b", re.I) for k, v in _DOMAINS.items()}


def domain_tag(text: str) -> str:
    for domain, pattern in _TAGS.items():
        if pattern.search(text):
            return domain
    return "general"


def normalized(text: str) -> str:
    text = PLACEHOLDER_RE.sub(" protected ", unicodedata.normalize("NFKC", text))
    return " ".join(re.findall(r"\w+", text.casefold()))


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Candidate:
    conversation: str
    src: str
    domain: str
    mapping: dict[str, str]

    @property
    def bucket(self) -> str:
        n = len(self.src.split())
        return "short" if n <= 12 else "medium" if n <= 26 else "long"

    def row(self, split: str, local: bool = False) -> dict:
        row = {
            "id": "s" + _digest(self.src),
            "conversation": "synthetic" if self.conversation == "synthetic" else "c" + _digest(self.conversation),
            "src": self.src,
            "domain": self.domain,
            "split": split,
        }
        if local:
            row["mapping"] = self.mapping
            if split == "sealed_holdout":
                row["conversation"] = self.conversation[:8]
        return row


def _transcript_lines(logs: Path):
    complete = logs / "transcript_full.jsonl"
    if complete.is_file():
        with complete.open(encoding="utf-8-sig") as stream:
            yield from stream
        return

    def chunk_order(path: Path):
        return [int(s) if s.isdigit() else s for s in re.split(r"(\d+)", path.name)]

    chunks = sorted((logs / "chunks" / "transcript_full").glob("*.jsonl"), key=chunk_order)
    if chunks:
        # A boundary may fall anywhere, even inside a UTF-8 code point or the BOM.
        with _Stream(chunks) as stream:
            for index, raw in enumerate(iter(stream.readline, b"")):
                yield raw.decode("utf-8-sig" if index == 0 else "utf-8")


def iter_thinking(brain_dir: Path):
    """Use full logs or their ordered chunks, never both, never tool/user text."""
    for folder in sorted(brain_dir.iterdir()):
        logs = folder / ".system_generated" / "logs"
        for line_number, line in enumerate(_transcript_lines(logs), 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                raise ValueError(f"invalid conversation JSON on line {line_number}") from None
            thinking = record.get("thinking")
            if isinstance(thinking, str) and thinking.strip():
                yield folder.name, thinking


def extract(brain_dir: Path, audit: SanitizationAudit) -> list[Candidate]:
    rows = []
    for conversation, text in iter_thinking(brain_dir):
        # Never split a private key block into seemingly harmless base64 lines.
        if "PRIVATE KEY" in text.upper() and not audit.accept(text):
            continue
        # Check complete sentences before a length split can separate a
        # credential label from the value that follows it.
        for part in segment(text, max_tokens=max(1, len(text))):
            original = part.restore()
            if not audit.accept(original):
                continue
            pieces = segment(original) if len(part.masked.split()) > 160 else [part]
            for piece in pieces:
                prose = PLACEHOLDER_RE.sub(" ", piece.masked)
                if len(re.findall(r"[A-Za-z]{2,}", prose)) < 4 or re.search(r"[\u4e00-\u9fff]", prose):
                    continue
                rows.append(Candidate(conversation, piece.masked, domain_tag(piece.restore()), piece.mapping))
    return rows


def partition(
    rows: list[Candidate], rng: random.Random, dev_conversations: int, holdout=HOLDOUT_PREFIXES
) -> dict[str, list[Candidate]]:
    """Greedily cover underrepresented domains using distinct dev conversations."""
    profiles = defaultdict(Counter)
    sealed = set()
    for row in rows:
        if row.conversation.startswith(tuple(holdout)):
            sealed.add(row.conversation)
        else:
            profiles[row.conversation][row.domain] += 1
            if row.mapping:
                profiles[row.conversation]["masked"] += 1
    if any(not any(c.startswith(p) for c in sealed) for p in holdout):
        raise ValueError("missing usable sealed holdout conversations")
    available = sorted(profiles)
    if not 0 < dev_conversations < len(available):
        raise ValueError("need separate non-empty dev and train conversation pools")
    rng.shuffle(available)
    dev = set()
    coverage = Counter()

    def score(conversation: str) -> float:
        profile = profiles[conversation]
        # Keep very large conversations available for training when smaller
        # ones already provide the same coverage.
        diversity = sum(min(n, 4) / (1 + coverage[tag]) for tag, n in profile.items())
        return diversity / max(1, sum(profile.values()) / 400)

    for _ in range(dev_conversations):
        selected = max(available, key=score)
        available.remove(selected)
        dev.add(selected)
        coverage.update(profiles[selected])
    pools = {"sealed_holdout": [], "dev": [], "train": []}
    for row in rows:
        name = (
            "sealed_holdout" if row.conversation in sealed else "dev" if row.conversation in dev else "train"
        )
        pools[name].append(row)
    return pools


def deduplicate(pools: dict[str, list[Candidate]]) -> dict[str, list[Candidate]]:
    """First pool owns each normalized source. Give sealed data priority."""
    unique = {}
    seen = set()
    for name, rows in pools.items():
        unique[name] = []
        for row in rows:
            key = normalized(row.src)
            if key and key not in seen:
                seen.add(key)
                unique[name].append(row)
    return unique


def assert_isolated(*groups: list[Candidate]) -> None:
    for key in (lambda r: r.conversation, lambda r: r.src, lambda r: normalized(r.src)):
        seen = set()
        for group in groups:
            values = {key(r) for r in group}
            if seen & values:
                raise AssertionError("cross-split leakage")
            seen.update(values)


def sample(
    rows: list[Candidate], size: int, rng: random.Random, cap: int | None = None, masked_share: float = 0.30
) -> list[Candidate]:
    """Cycle through available domain and length strata within a mask quota."""
    bins = defaultdict(list)
    for row in rows:
        bins[bool(row.mapping), row.domain, row.bucket].append(row)
    for group in bins.values():
        rng.shuffle(group)
    usage = Counter()
    domains = Counter()
    lengths = Counter()
    result = []
    masked = 0
    keys = list(bins)
    rng.shuffle(keys)
    while len(result) < size and keys:
        # Reserve scarce protected examples before filling per-conversation caps.
        want_mask = masked < round(size * masked_share)
        key = min(keys, key=lambda k: (k[0] != want_mask, domains[k[1]], lengths[k[2]]))
        group = bins[key]
        row = group.pop()
        if not group:
            keys.remove(key)
        if cap is not None and usage[row.conversation] >= cap:
            continue
        usage[row.conversation] += 1
        domains[row.domain] += 1
        lengths[key[2]] += 1
        result.append(row)
        masked += bool(row.mapping)
    if len(result) != size:
        raise ValueError(f"insufficient eligible examples: requested {size}, available {len(result)}")
    rng.shuffle(result)
    return result


def pilot(rows: list[Candidate], seed: int = 42) -> dict[str, list[Candidate]]:
    rng = random.Random(seed)
    pools = partition(rows, rng, 18)
    replay = [Candidate("replay", text, "general", {}) for text in replay_sentences()]
    pools = deduplicate(
        {
            "sealed_holdout": pools["sealed_holdout"],
            "replay_general": replay,
            "dev": pools["dev"],
            "train": pools["train"],
        }
    )
    sealed, replay, dev, train = pools.values()
    if len(replay) != 500 or {row.conversation[:8] for row in sealed} != set(HOLDOUT_PREFIXES):
        raise ValueError("deduplication exhausted replay or a sealed conversation")
    assert_isolated(sealed, dev, train + replay)
    domain = sample(train, 2000, rng, cap=30)
    if not 500 <= sum(bool(r.mapping) for r in domain) <= 700:
        raise ValueError("train placeholder share outside 25–35%")
    dev_eval = sample(dev, 300, rng, masked_share=0.4)
    compare = sample(dev_eval, 150, rng, masked_share=0.5)
    return {
        "train_domain": domain,
        "replay_general": replay,
        "dev_eval": dev_eval,
        "teacher_compare": compare,
        "placeholder_stress": _stress(dev + train, domain + dev_eval, rng),
        "sealed_holdout": sealed,
    }


def _stress(pool: list[Candidate], selected: list[Candidate], rng: random.Random) -> list[Candidate]:
    used = {r.src for r in selected}
    stress = [r for r in pool if r.mapping and r.src not in used]
    rng.shuffle(stress)
    stress.sort(key=lambda r: (len(r.mapping), max(map(len, r.mapping.values()))), reverse=True)
    if len(stress) < 500:
        raise ValueError("insufficient unused protected examples for stress set")
    return stress[:500]


def _synthetic_candidates() -> list[Candidate]:
    audit = SanitizationAudit()
    rows = []
    for text in synthetic_term_sentences():
        if not audit.accept(text):
            raise ValueError("privacy audit failed for synthetic input")
        for piece in segment(text):
            rows.append(Candidate("synthetic", piece.masked, SYNTHETIC_DOMAINS[text], piece.mapping))
    return rows


def full(rows: list[Candidate], seed: int = 42) -> dict[str, list[Candidate]]:
    rng = random.Random(seed)
    pools = partition(rows, rng, 18)
    # Reserve evaluation sources first. Remove curated examples from the real
    # training pool before sampling so they cannot reduce the 16,000-row quota.
    unique = deduplicate({
        "sealed_holdout": pools["sealed_holdout"],
        "dev": pools["dev"],
        "replay_general": [Candidate("replay", text, "general", {}) for text in replay_sentences(4400)],
        "synthetic": _synthetic_candidates(),
        "train": pools["train"],
    })
    sealed, dev, replay, synthetic, train = unique.values()
    if len(replay) != 4400 or {row.conversation[:8] for row in sealed} != set(HOLDOUT_PREFIXES):
        raise ValueError("deduplication exhausted replay or a sealed conversation")
    assert_isolated(sealed, dev, train + synthetic + replay)
    real = sample(train, 16_000, rng, cap=800, masked_share=0.26)
    if not 0.22 <= sum(bool(r.mapping) for r in real) / len(real) <= 0.35:
        raise ValueError("train placeholder share outside 22–35%")
    dev_eval = sample(dev, 500, rng, masked_share=0.4)
    return {
        "train_domain": real + synthetic,
        "replay_general": replay,
        "dev_eval": dev_eval,
        "placeholder_stress": _stress(dev + train, real + dev_eval, rng),
        "sealed_holdout": sealed,
    }


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def build(brain_dir: Path, output: Path, seed: int = 42, profile: str = "pilot") -> dict:
    if profile not in ("pilot", "full"):
        raise ValueError("profile must be pilot or full")
    if output.exists():
        raise FileExistsError(f"choose a fresh output directory for this {profile}")
    audit = SanitizationAudit()
    builder = pilot if profile == "pilot" else full
    splits = builder(extract(brain_dir, audit), seed)
    export = {k: [r.row(k) for r in rows] for k, rows in splits.items() if k != "sealed_holdout"}
    local = {k: [r.row(k, local=True) for r in splits[k]] for k in ("sealed_holdout", "placeholder_stress")}
    report = audit.verify(export)
    report["seed"] = seed
    report["splits"] = {
        k: {
            "size": len(rows),
            "conversations": len({r.conversation for r in rows}),
            "domains": dict(Counter(r.domain for r in rows)),
            "lengths": dict(Counter(r.bucket for r in rows)),
            "masked": sum(bool(r.mapping) for r in rows),
        }
        for k, rows in splits.items()
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    root = output.with_name(f".{output.name}-{uuid.uuid4().hex}.staging")
    root.mkdir()
    try:
        for subdir, files in (("export", export), ("local", local)):
            directory = root / subdir
            directory.mkdir(parents=True)
            for name, records in files.items():
                _write_jsonl(directory / f"{name}.jsonl", records)
        (root / "export" / "sanitization_audit.json").write_text(
            json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
        )
        root.rename(output)
    except BaseException:
        shutil.rmtree(root)
        raise
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--brain-dir", type=Path, default=DEFAULT_BRAIN_DIR)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--profile", choices=("pilot", "full"), default="pilot")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    output = args.output or Path("data") / args.profile
    print(json.dumps(build(args.brain_dir, output, args.seed, args.profile), indent=2))


if __name__ == "__main__":
    main()
