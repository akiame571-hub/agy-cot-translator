import json
import os
import re
import runpy
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from cot_translator.mcp_server import MIME, URI

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts/install_plugin.py"
PANEL = ROOT / "dist/panel.html"


def deploy(target, *options):
    response = subprocess.run(
        [sys.executable, "-B", str(INSTALLER), "--skip-build", "--target", str(target), *options],
        cwd=ROOT, check=True, capture_output=True, timeout=20,
    )
    return json.loads(response.stdout)


def config_at(target):
    config = json.loads((target / "mcp_config.json").read_text(encoding="utf-8"))
    assert list(config) == ["mcpServers"]
    assert list(config["mcpServers"]) == ["cot-translator"]
    return config["mcpServers"]["cot-translator"]


def test_installed_manifest_assets_and_panel(work_dir):
    target = work_dir / "插件 with spaces"
    summary = deploy(target)
    assert summary["target"] == str(target)
    assert set(summary["files"]) == {
        "plugin.json", "assets/logo.svg", "skills/cot-translator/SKILL.md",
        "dist/panel.html", "mcp_config.json",
    }
    assert summary["files"] == {
        file.relative_to(target).as_posix(): file.stat().st_size
        for file in target.rglob("*") if file.is_file()
    }
    plugin = json.loads((target / "plugin.json").read_text(encoding="utf-8"))
    assert set(plugin) == {
        "name", "displayName", "version", "description", "author", "homepage", "repository", "logo", "suggestedPrompts",
    }
    assert plugin["name"] == "cot-translator"
    assert plugin["version"] == "0.1.0"
    assert plugin["displayName"] == "离线思维链汉化 (CoT Translator)"
    assert len(set(plugin["suggestedPrompts"])) == 3
    assert plugin["logo"] == "assets/logo.svg"
    logo = ET.parse(target / plugin["logo"]).getroot()
    assert logo.tag == "{http://www.w3.org/2000/svg}svg"
    assert logo.attrib["viewBox"] == "0 0 128 128"
    skill = (target / "skills/cot-translator/SKILL.md").read_text(encoding="utf-8")
    assert "open_cot_translator" in skill
    html = (target / "dist/panel.html").read_bytes()
    assert html == PANEL.read_bytes()
    assert 0 < len(html) < 400_000
    assert b"<script>" in html and b"<style>" in html and b'<svg viewBox="0 0 128 128"' in html
    assert not re.search(rb"<meta\b[^>]*content-security-policy", html, re.I)
    assert not re.search(rb"<(?:script\b[^>]*\bsrc|link\b[^>]*\bhref)\s*=", html, re.I)
    script, = re.findall(rb"<script>(.*?)</script>", html, re.S)
    assert b"cot_poll" in script and b"cot_translate" in script
    assert b"DecompressionStream" not in script and b'createElement("script")' not in script
    css, = re.findall(rb"<style>(.*?)</style>", html, re.S)
    assert not re.search(rb"@import\b|url\s*\(", css, re.I)


def test_installed_config_boots_real_mcp_resource(work_dir):
    target = work_dir / "plugin"
    deploy(target)
    server = config_at(target)
    python = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    assert server["command"] == str(python.resolve())
    assert server["args"] == [
        "-B", "-u", "-X", "utf8", "-m", "cot_translator.mcp_server",
        "--data-dir", "${PLUGIN_DATA}", "--models-dir", str((ROOT / "models").resolve()),
        "--html", "${PLUGIN_ROOT}/dist/panel.html",
    ]
    assert server["env"] == {
        "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1", "PYTHONNOUSERSITE": "1",
    }
    data = work_dir / "plugin data"
    args = [arg.replace("${PLUGIN_ROOT}", str(target)).replace("${PLUGIN_DATA}", str(data))
            for arg in server["args"]]
    env = {**os.environ, **server["env"]}
    for variable in ("COT_APP_HTML", "COT_MODEL_DIR", "ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN"):
        env.pop(variable, None)
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "resources/read", "params": {"uri": URI}},
    ]
    process = subprocess.run(
        [server["command"], *args], cwd=target, env=env,
        input=b"".join(json.dumps(message).encode() + b"\n" for message in requests),
        capture_output=True, check=True, timeout=20,
    )
    assert not process.stderr
    init, read = map(json.loads, process.stdout.splitlines())
    assert init["result"]["serverInfo"]["name"] == "cot-translator"
    resource, = read["result"]["contents"]
    assert resource["uri"] == URI == "ui://cot-translator/panel.html"
    assert resource["mimeType"] == MIME == "text/html;profile=mcp-app"
    assert resource["text"] == (target / "dist/panel.html").read_text(encoding="utf-8")
    assert (data / "cache.sqlite3").is_file()


def test_reinstall_with_explicit_paths_keeps_unrelated_files(work_dir):
    target = work_dir / "installed"
    deploy(target)
    (target / "existing").write_bytes(b"keep")
    models = work_dir / "自定义 models"
    models.mkdir()
    deploy(target, "--python", sys.executable, "--models-dir", str(models))
    config = config_at(target)
    assert config["command"] == str(Path(sys.executable).resolve())
    assert config["args"][config["args"].index("--models-dir") + 1] == str(models)
    assert (target / "existing").read_bytes() == b"keep"
    assert not list(target.rglob("*.tmp"))


def test_partial_update_rolls_back_files_when_destination_is_blocked(work_dir):
    target = work_dir / "installed"
    deploy(target)
    logo = target / "assets/logo.svg"
    logo.write_bytes(b"previous version")
    (target / "dist/panel.html").unlink()
    config = target / "mcp_config.json"
    config.unlink()
    config.mkdir()
    with pytest.raises(subprocess.CalledProcessError):
        deploy(target)
    assert logo.read_bytes() == b"previous version"
    assert not (target / "dist/panel.html").exists()
    assert config.is_dir()
    assert not list(target.rglob("*.tmp"))


def test_rejects_oversized_or_external_panels(work_dir):
    validate = runpy.run_path(str(INSTALLER))["panel_bytes"]
    candidate = work_dir / "panel.html"
    script = b"<script>void 0</script>"
    for data in (
        b"", script.ljust(400_000), script + b'<SCRIPT defer SRC ="external.js"></SCRIPT>',
        script + b"<LINK rel=stylesheet HREF='external.css'>", script + b"https://example.org",
        script + b"<style>@import 'theme.css'</style>",
        script + b"<STYLE media='screen'>body { background: URL(logo.png) }</STYLE>",
        b'<script>fetch("https://json-schema.org/unexpected")</script>',
        b'<script>fetch("https://example.org/file.js")</script>',
        script + b'<img src="https://json-schema.org/draft/2020-12/schema">',
    ):
        candidate.write_bytes(data)
        with pytest.raises(ValueError):
            validate(candidate)
