"""The entrypoint registry (deploy/entrypoints.json: 11 §2.O, 00-R25; the listener rule 13 §A9) against the tree.

`modules` are the files that open a listener, a serial port or a camera; every one must be registered and every
registered one must still do it. `files` and `dirs` cover the other `if __name__ == "__main__"` modules: each
entrypoint has a role, says whether it touches hardware, and names the owner it must check (`owner_check`).
docs/entrypoints.md must name every service and lab; the paths the docs cite must exist.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

SELECTED_BY = ("*.py", "*.sh", "docs/entrypoints.md", "deploy/*")
ROOT = Path(__file__).resolve().parent.parent  # not tests.conftest: that imports the plant, and its warm-up needs fresh assets

REG = ROOT / "deploy" / "entrypoints.json"
LISTENER = re.compile(r"run_app\(|HTTPServer\(|serve_forever\(|TCPSite\(|serial\.Serial\(|open_serial\(|SerialTransport\(|UsbSource\(|cv2\.VideoCapture\(")
MAIN = re.compile(r"""if __name__ == ["']__main__["']""")
ROLES = {"service", "client", "lab", "analysis", "study", "build", "tool", "library"}
OWNERS = {"serial", "camera", "serial+camera", "n/a"}
DOCS = ("docs/entrypoints.md", "docs/deploy.md", "CLAUDE.md")  # docs/deploy.md is P4.6's: checked once it exists
OUTSIDE = ("hwc/", "design/out/", "cad/out/", "web/assets/")  # hwc/ is the hw-console package (a dependency, `hwc path web`); design/out, cad/out, web/assets are built products
CITED = re.compile(r"`([A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+\.[A-Za-z0-9]+)`")  # `dir/with.ext` in backticks


def registry() -> dict:
    return json.loads(REG.read_text())


def text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8", errors="ignore")


def tracked_py() -> list[str]:
    """The repo's .py files outside tests/ (git's list: a .claude worktree or a build product is not an entrypoint)."""
    out = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [p for p in out.splitlines() if not p.startswith("tests/")]


def test_every_listener_is_registered():
    hits = {p for p in tracked_py() if LISTENER.search(text(p))}
    modules = set(registry()["modules"])
    assert not hits - modules, f"listeners, serial ports or cameras not in deploy/entrypoints.json: {sorted(hits - modules)}"
    assert not modules - hits, f"registered as listeners but none is left (drop them): {sorted(modules - hits)}"


def test_entrypoints_doc_names_every_service_and_lab():
    doc = text("docs/entrypoints.md")
    reg = registry()
    for section in ("modules", "files"):
        for path, entry in reg[section].items():
            if entry["role"] in ("service", "lab"):
                assert path in doc, f"docs/entrypoints.md does not name {path} ({entry['role']})"


def test_doc_paths_exist():
    for name in DOCS:
        if not (ROOT / name).exists():
            assert name == "docs/deploy.md", f"{name} is missing"
            continue
        for path in CITED.findall(text(name)):
            if not path.startswith(OUTSIDE):
                assert (ROOT / path).exists(), f"{name} cites {path}, which does not exist"


def test_no_orphan_entrypoints():
    reg = registry()
    for section in ("modules", "files"):
        for path, entry in reg[section].items():
            assert (ROOT / path).exists(), f"{section}: {path} is registered but does not exist"
            assert entry["role"] in ROLES, f"{path}: role {entry['role']!r} is not one of {sorted(ROLES)}"
            assert entry["owner_check"] in OWNERS, f"{path}: owner_check {entry['owner_check']!r} is not one of {sorted(OWNERS)}"
            assert entry["hardware"] == (entry["owner_check"] != "n/a"), f"{path}: hardware and owner_check disagree"
            assert entry["role"] != "lab" or entry["hardware"], f"{path}: a lab touches hardware (13 §A3)"
    dirs = tuple(reg["dirs"])
    registered = set(reg["modules"]) | set(reg["files"])
    orphans = [p for p in tracked_py() if MAIN.search(text(p)) and p not in registered and not p.startswith(dirs)]
    assert not orphans, f"entrypoints with no registry entry (add them to deploy/entrypoints.json): {orphans}"
