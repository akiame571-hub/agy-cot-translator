import json
import random
from collections import Counter

import pytest

from cot_translator import corpus
from cot_translator.corpus import (
    HOLDOUT_PREFIXES,
    Candidate,
    assert_isolated,
    build,
    deduplicate,
    extract,
    iter_thinking,
    normalized,
    partition,
    sample,
)
from cot_translator.protect import mask
from cot_translator.replay_seed import CONTRASTS, replay_sentences
from cot_translator.sanitize import SanitizationAudit


def candidate(cid, text):
    src, mapping = mask(text)
    return Candidate(cid, src, "general", mapping)


def test_post_mask_exact_and_normalized_deduplication():
    sealed = candidate("hold", "Change the file first.js now.")
    dev = candidate("dev", "Change the file second.js now.")
    train = candidate("train", "CHANGE  the file third.js now!")
    assert sealed.src == dev.src
    assert normalized(sealed.src) == normalized(train.src)
    with pytest.raises(AssertionError):
        assert_isolated([sealed], [dev])
    with pytest.raises(AssertionError):
        assert_isolated([sealed], [train])
    with pytest.raises(AssertionError):
        assert_isolated([sealed], [candidate("hold", "Completely different prose.")])
    unique = deduplicate({"sealed": [sealed], "dev": [dev], "train": [train]})
    assert unique == {"sealed": [sealed], "dev": [], "train": []}


def test_extraction_scans_original_and_only_uses_thinking(work_dir):
    logs = work_dir / "sample" / ".system_generated" / "logs"
    chunks = logs / "chunks" / "transcript_full"
    chunks.mkdir(parents=True)
    record = {
        "content": "The unrelated content should stay local.",
        "thinking": "Please open `name@example.com` in the editor. Please inspect the CPU usage now.",
    }
    complete = logs / "transcript_full.jsonl"
    complete.write_text(json.dumps(record), encoding="utf-8")
    (chunks / "000.jsonl").write_text(json.dumps(record), encoding="utf-8")
    assert list(iter_thinking(work_dir)) == [("sample", record["thinking"])]
    complete.unlink()
    audit = SanitizationAudit()
    rows = extract(work_dir, audit)
    assert [r.src for r in rows] == ["Please inspect the [T0] usage now."]
    assert audit.reasons == {"email": 1}
    assert "mapping" not in rows[0].row("dev_eval")
    assert "CPU" not in json.dumps(rows[0].row("dev_eval"))


def test_conversation_and_size_failures():
    rows = [candidate("only", "Some unique technical text.")]
    with pytest.raises(ValueError, match="sealed"):
        partition(rows, random.Random(1), 18)
    with pytest.raises(ValueError, match="conversation"):
        partition(rows, random.Random(1), 1, holdout=())
    with pytest.raises(ValueError, match="insufficient"):
        sample(rows * 4, 4, random.Random(1), cap=2)


def test_credential_cannot_escape_through_clause_split(work_dir):
    logs = work_dir / "fixture" / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    record = {"thinking": "word " * 158 + "the password: fixture has several more words."}
    (logs / "transcript_full.jsonl").write_text(json.dumps(record), encoding="utf-8")
    audit = SanitizationAudit()
    assert extract(work_dir, audit) == []
    assert audit.reasons == {"password": 1}


def test_replay_is_unique_and_has_contrasts():
    assert len(set(replay_sentences())) == 500
    assert len(set(CONTRASTS)) == 100
    for term in ("state", "capital", "tip", "artifact", "tunnel", "listener"):
        assert any(term in row for row in CONTRASTS)


def test_full_size_pilot_is_reproducible_isolated_and_audited(monkeypatch, work_dir):
    domains = list(corpus._DOMAINS) + ["general"]
    rows = []
    for i, cid in enumerate(
        [p + "-fixture" for p in HOLDOUT_PREFIXES] + [f"fixture-{i}" for i in range(105)]
    ):
        for j in range(45):
            source = f"Look at the numbered sample {i} section {j}."
            if j % 2:
                source += " [T0] [T1]"
            mapping = {"[T0]": "CPU", "[T1]": "GPU"} if j % 2 else {}
            rows.append(Candidate(cid, source, domains[j % 6], mapping))
    monkeypatch.setattr(corpus, "extract", lambda *_: rows)
    output = work_dir / "pilot"
    report = build(work_dir, output)
    assert report["passed"]
    assert report["audited_rows"] == {
        "train_domain": 2000,
        "replay_general": 500,
        "dev_eval": 300,
        "teacher_compare": 150,
        "placeholder_stress": 500,
    }
    assert report["splits"]["sealed_holdout"]["conversations"] == 8
    assert report["splits"]["dev_eval"]["conversations"] == 18
    assert not (output / "export" / "sealed_holdout.jsonl").exists()
    assert (output / "local" / "sealed_holdout.jsonl").exists()
    assert (output / "export" / "sanitization_audit.json").is_file()
    export = {
        p.stem: [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()]
        for p in (output / "export").glob("*.jsonl")
    }
    ids = {name: {r["id"] for r in rows} for name, rows in export.items()}
    assert ids["teacher_compare"] <= ids["dev_eval"]
    assert ids["train_domain"].isdisjoint(ids["placeholder_stress"] | ids["dev_eval"])
    train = export["train_domain"]
    assert sum("[T0]" in r["src"] for r in train) == 600
    assert max(Counter(r["conversation"] for r in train).values()) <= 30
    assert not {r["conversation"] for r in train} & {r["conversation"] for r in export["dev_eval"]}
    assert all("mapping" not in r and "fixture" not in str(r) for values in export.values() for r in values)
    other = work_dir / "other"
    assert build(work_dir, other) == report
    for file in (output / "export").iterdir():
        assert file.read_bytes() == (other / "export" / file.name).read_bytes()
    with pytest.raises(FileExistsError):
        build(work_dir, output)
