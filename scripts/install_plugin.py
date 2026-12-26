"""Build and install the Antigravity plugin, keeping its Python runtime in this checkout."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugin"
DEFAULT_TARGET = Path.home() / ".gemini/config/plugins/cot-translator"
PLUGIN_DATA = Path.home() / ".gemini/antigravity/plugin_data/cot-translator"
SIDECAR = "sidecars/cot-translator"
DEFAULT_PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
ASSETS = ("assets/logo.svg", "skills/cot-translator/SKILL.md")
EXTERNAL = re.compile(r"<(?:script\b[^>]*\bsrc|link\b[^>]*\bhref)\s*=", re.I)


def panel_bytes(path: Path) -> bytes:
    panel = path.read_bytes()
    if not 0 < len(panel) < 400_000:
        raise ValueError("panel.html must be nonempty and smaller than 400,000 bytes")
    html = panel.decode("utf-8")
    script = re.search(r"<script>(.*?)</script>", html, re.S)
    if (EXTERNAL.search(html) or not script or not script[1].strip()
            or len(re.findall(r"<script\b", html, re.I)) != 1):
        raise ValueError("panel.html must contain a self-contained inline application")
    styles = re.findall(r"<style\b[^>]*>(.*?)</style\s*>", html, re.I | re.S)
    if any(re.search(r"@import\b|url\s*\(", css, re.I) for css in styles):
        raise ValueError("External CSS reference in panel.html")
    if re.search(r"https?://", html, re.I):
        raise ValueError("Unexpected HTTP URL in panel.html")
    return panel


def render_config(python: Path, models: Path) -> bytes:
    if not python.is_file():
        raise FileNotFoundError(f"Python interpreter not found: {python}")
    config = json.loads((PLUGIN / "mcp_config.template.json").read_text(encoding="utf-8"))
    server = config["mcpServers"]["cot-translator"]
    paths = {"${PYTHON}": str(python), "${SRC}": str(ROOT / "src"), "${MODELS_DIR}": str(models)}
    server["command"] = paths[server["command"]]
    server["args"] = [paths.get(arg, arg) for arg in server["args"]]
    env = server["env"]
    env["PYTHONPATH"] = paths[env["PYTHONPATH"]]
    return (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode()


def sidecar_files(target: Path, python: Path, models: Path) -> dict[str, bytes]:
    launcher = f"{SIDECAR}/launch_sidecar.py"
    script = (
        "import sys\n"
        f"sys.path.insert(0, {str(ROOT / 'src')!r})\n"
        "from cot_translator.sidecar_server import main\n"
        "main()\n"
    )
    config = {
        "command": str(python),
        "args": ["-B", "-u", "-X", "utf8", "-I", str(target / launcher),
                 "--data-dir", str(PLUGIN_DATA), "--models-dir", str(models),
                 "--html", str(target / "dist/panel.html")],
        "restart_policy": "always",
        "display_name": "思维链翻译",
        "description": "纯离线、0 显存、极低内存的 Antigravity 思维链实时中文翻译侧边栏。",
        "has_web_ui": True,
        "ui_config": {
            "display_name": "思维链翻译",
            "views": [{"title": "思维链翻译", "path": "/panel.html",
                       "entrypoint": "SIDECAR_UI_ENTRYPOINT_AUX_PANE"}],
        },
    }
    return {launcher: script.encode(),
            f"{SIDECAR}/sidecar.json": (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode()}


def replace_file(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_bytes(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def install(target: Path, files: dict[str, bytes]) -> None:
    # Publish the manifest last. Keep unrelated files and restore an existing
    # installation if a later replacement fails (e.g. an open Windows file).
    previous = {}
    new_dirs = set()
    try:
        for name, data in files.items():
            path = target / name
            if not path.resolve().is_relative_to(target):
                raise ValueError(f"Plugin destination leaves target: {name}")
            for parent in path.parents:
                if parent.exists() or not parent.is_relative_to(target):
                    break
                new_dirs.add(parent)
            old = path.read_bytes() if path.exists() else None
            replace_file(path, data)
            previous[path] = old
    except BaseException:
        for path, old in reversed(previous.items()):
            if old is None:
                path.unlink(missing_ok=True)
            else:
                replace_file(path, old)
        for directory in sorted(new_dirs, key=lambda p: len(p.parts), reverse=True):
            if directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=DEFAULT_TARGET)
    parser.add_argument("--skip-build", action="store_true", help="Use the existing dist/panel.html")
    parser.add_argument("--python", type=Path, default=DEFAULT_PYTHON)
    parser.add_argument("--models-dir", type=Path, default=ROOT / "models")
    args = parser.parse_args()
    target = args.target.expanduser().resolve()
    try:
        if not args.skip_build:
            npm = "npm.cmd" if os.name == "nt" else "npm"
            subprocess.run([npm, "run", "build"], cwd=ROOT / "ui", stdout=sys.stderr, check=True)
        files = {name: (PLUGIN / name).read_bytes() for name in ASSETS}
        files["dist/panel.html"] = panel_bytes(ROOT / "dist/panel.html")
        python = args.python.expanduser().resolve()
        models = args.models_dir.expanduser().resolve()
        files.update(sidecar_files(target, python, models))
        files["mcp_config.json"] = render_config(python, models)
        files["plugin.json"] = (PLUGIN / "plugin.json").read_bytes()
        json.loads(files["plugin.json"])
        install(target, files)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    print(json.dumps({"target": str(target), "files": {key: len(data) for key, data in files.items()}}))


if __name__ == "__main__":
    main()
