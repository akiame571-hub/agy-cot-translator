import pytest

from cot_translator.protect import mask, restore, segment, verify_placeholders


@pytest.mark.parametrize(
    "atom",
    [
        "rpg_stage.js",
        "v1.5.28",
        "https://example.com/a.b?x=1",
        r"C:\tmp\foo.bar",
        r"\\fileserver\share\file.txt",
        "/usr/local/bin/hello",
        "~/local/bin",
        r'"C:\Program Files\my app\foo.js"',
        "`x.a = 1. Done!`",
        "```py\none. two.\n\nGPU\n```",
        "~~~\nline. line.\n~~~",
        "$a.b + c$",
        "$$v = 1.2.\n\nx$$",
        "snake_case",
        "camelCase",
        "xY",
        "--timeout-sec",
        "[T035]",
        "⟦T42⟧",
    ],
)
def test_atom_before_split(atom):
    original = f"Use {atom}. Next CPU."
    parts = segment(original)
    assert [p.masked for p in parts] == ["Use [T0].", "Next [T0]."]
    assert parts[0].mapping == {"[T0]": atom}
    assert "".join(p.prefix + p.restore() + p.separator for p in parts) == original


def test_exact_acronym_inventory_and_prose():
    acronyms = """MCP GPU IME DOM API CLI SQL WASM INT8 UTF-8 BF16 FP16 CPU RAM VRAM JSONL HTTP HTML CSS URL ADB SSH CUDA PDF YAML JSON XML CSV TSV GUI UI UX SDK IDE LSP CDP LLM NMT BLEU RSS OOM QPS CU OS VM IP DNS TLS SSL JWT OAuth UTF ASCII REGEX AST DAG FIFO LRU WAL IPC RGB RGBA UV 3D 2D VRM GLB FBX OBJ PNG SVG JPG MP4 WAV TS JS PY RS CPP"""
    masked, mapping = mask(acronyms)
    assert list(mapping.values()) == acronyms.split()
    assert restore(masked, mapping) == acronyms
    prose = "state norm tunneling collider fallback listener heuristic solver buffer toggle metric capitalization pinyin"
    assert mask(prose) == (prose, {})


def test_literal_tags_and_nested_tags_are_not_recursively_replaced():
    text = "[T1] `This includes [T2], [T1] and GPU.` [T0] [T1]"
    masked, mapping = mask(text)
    assert masked == "[T0] [T1] [T2] [T3]"
    assert restore(masked, mapping) == text
    assert restore("[T1] [T0]", {"[T0]": "[T1]", "[T1]": "[T0]"}) == "[T0] [T1]"


@pytest.mark.parametrize("bad", ["[T0]", "[T0][T0]", "[T1][T1]", "[T0][T1][T3]", "[T00][T1]"])
def test_multiset_fails_closed(bad):
    assert not verify_placeholders("[T0][T1]", bad)
    with pytest.raises(ValueError, match="multiset"):
        restore(bad, {"[T0]": "one", "[T1]": "two"})


def test_reordering_and_counts():
    assert verify_placeholders("[T0] [T1] [T0]", "[T1] then [T0][T0]")
    assert not verify_placeholders("[T0][T1][T0]", "[T0][T1]")
    assert not verify_placeholders("plain", "[T0]")


@pytest.mark.parametrize("text", ["", " \n\t", "\n\nFirst.\n\nNext. \r\n", "A paragraph\r\n\r\nNext."])
def test_lossless_whitespace(text):
    parts = segment(text)
    assert "".join(p.prefix + p.restore() + p.separator for p in parts) == text


def test_paragraph_boundary_and_clause_split():
    text = "  First GPU.\n\nCheck CPU now, then use GPU again; end here."
    parts = segment(text, max_tokens=4)
    assert parts[0].separator == "\n\n"
    assert [p.masked for p in parts] == [
        "First [T0].",
        "Check [T0] now,",
        "then use [T0] again;",
        "end here.",
    ]
    assert "".join(p.prefix + p.restore() + p.separator for p in parts) == text
    text = "word " * 156 + "GPU, then look at the new listener."
    assert len(segment(text)) == 2
    assert segment(text)[0].masked.endswith("[T0],")
    with pytest.raises(ValueError):
        segment(text, max_tokens=0)
