"""The entrypoint registry (deploy/entrypoints.json) against the tree.

`modules` are the files that open a listener, a serial port or a camera; every one must be registered and every
registered one must still do it. `files` and `dirs` cover the other `if __name__ == "__main__"` modules: each
entrypoint has a role, says whether it touches hardware, and names the owner it must check (`owner_check`).
docs/entrypoints.md must name every service and lab; the paths the docs cite must exist.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.helpers import tracked

SELECTED_BY = ("*.py", "*.sh", "docs/entrypoints.md", "deploy/*")
ROOT = (
    Path(__file__).resolve().parent.parent
)  # not tests.conftest: that imports the plant, and its warm-up needs fresh assets

REG = ROOT / "deploy" / "entrypoints.json"
LISTENER = re.compile(
    r"run_app\(|serve_with_signals\(|HTTPServer\(|serve_forever\(|TCPSite\(|serial\.Serial\(|open_serial\(|SerialTransport\(|UsbSource\(|cv2\.VideoCapture\(|\.AVCaptureSession\."
)
MAIN = re.compile(r"""if __name__ == ["']__main__["']""")
ROLES = {"service", "client", "lab", "analysis", "study", "build", "tool", "library"}
OWNERS = {"serial", "camera", "serial+camera", "n/a"}
DOCS = ("docs/entrypoints.md", "CLAUDE.md")  # the operator docs whose cited paths must exist
OUTSIDE = (
    "hwc/",
    "design/out/",
    "cad/out/",
    "web/assets/",
)  # hwc/ is the hw-console package (a dependency, `hwc path web`); design/out, cad/out, web/assets are built products
CITED = re.compile(r"`([A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+\.[A-Za-z0-9]+)`")  # `dir/with.ext` in backticks


def registry() -> dict:
    return json.loads(REG.read_text())


def text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8", errors="ignore")


def tracked_py() -> list[str]:
    """The repo's .py files outside tests/ (git's list: a .claude worktree or a build product is not an entrypoint)."""
    return [p for p in tracked(".py") if not p.startswith("tests/")]


def test_every_listener_is_registered():
    hits = {p for p in tracked_py() if LISTENER.search(text(p))}
    modules = set(registry()["modules"])
    assert not hits - modules, (
        f"listeners, serial ports or cameras not in deploy/entrypoints.json: {sorted(hits - modules)}"
    )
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
        for path in CITED.findall(text(name)):
            if not path.startswith(OUTSIDE):
                assert (ROOT / path).exists(), f"{name} cites {path}, which does not exist"


def start_able() -> set[str]:
    """The programs a file can start: a `__main__` guard, or a package's __main__ module (`python -m host.client` has none)."""
    return {p for p in tracked_py() if MAIN.search(text(p)) or p.endswith("/__main__.py")}


def test_no_orphan_entrypoints():
    reg = registry()
    for section in ("modules", "files"):
        for path, entry in reg[section].items():
            assert (ROOT / path).exists(), f"{section}: {path} is registered but does not exist"
            assert entry["role"] in ROLES, f"{path}: role {entry['role']!r} is not one of {sorted(ROLES)}"
            assert entry["owner_check"] in OWNERS, (
                f"{path}: owner_check {entry['owner_check']!r} is not one of {sorted(OWNERS)}"
            )
            assert entry["hardware"] == (entry["owner_check"] != "n/a"), f"{path}: hardware and owner_check disagree"
            assert entry["role"] != "lab" or entry["hardware"], f"{path}: a lab touches hardware"
    dirs = tuple(reg["dirs"])
    registered = set(reg["modules"]) | set(reg["files"])
    orphans = [p for p in start_able() if p not in registered and not p.startswith(dirs)]
    assert not orphans, (
        f'programs with an `if __name__ == "__main__"` guard (or __main__.py) and no entry: {sorted(orphans)}. Add each to "files" in deploy/entrypoints.json as '
        f'{{"role": one of {sorted(ROLES)}, "hardware": true|false, "owner_check": one of {sorted(OWNERS)}}}, or remove the guard'
    )


def test_registry_and_code_agree_on_start_able_programs():
    """Every program the code can start is an entry (none missing, none stale: a `files` entry whose program lost its guard is stale),
    and every program the verb table names as a script (host/contract/verbtable.py: `cal fit` runs host.calrun.boardcal as a job) is one."""
    reg = registry()
    starts = start_able()
    dirs = tuple(reg["dirs"])
    files = set(reg["files"])
    stale = sorted(p for p in files if p not in starts)
    assert not stale, (
        f'deploy/entrypoints.json "files" lists {stale}, which have no __main__ guard any more: delete those entries (or restore the guard)'
    )
    contract = " ".join(
        text(f) for f in ("host/contract/verbtable.py", "host/contract/calrows.py", "host/contract/verbs.py")
    )
    cited = {
        m.rstrip(".").replace(".", "/") + ".py"
        for m in re.findall(
            r"\b((?:host|core|space|ident|vision|twin|plant|control|evals|mech|source|bench)"
            r"\.[a-z_][\w.]*)",
            contract,
        )
    }
    verb_scripts = {p for p in cited if p in starts}
    missing = sorted(p for p in starts - files - set(reg["modules"]) if not p.startswith(dirs))
    assert not missing, (
        f'start-able programs with no entry: {missing}. Add each to "files" in deploy/entrypoints.json: {{"role": ..., "hardware": ..., "owner_check": ...}} (see an existing entry)'
    )
    assert verb_scripts <= files | set(reg["modules"]), (
        f"verb-named scripts with no entry: {sorted(verb_scripts - files - set(reg['modules']))}"
    )
