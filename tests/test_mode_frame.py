"""#345: Host.frame reads `mode.frame` on every camera frame (host/session/host.py Mode: None for a mode that takes no frames). A mode class
that does not declare it kills the host the first time a frame comes while it runs (the SIM hub, 2026-12-05: a Go move). Every class in
host/ with a mode's `pose(self, t, host)` declares `frame`."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "host"
SELECTED_BY = ("host/*.py",)


def _modes() -> list[tuple[str, ast.ClassDef]]:
    out = []
    for path in sorted(ROOT.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if (
                        isinstance(item, ast.FunctionDef)
                        and item.name == "pose"
                        and [a.arg for a in item.args.args] == ["self", "t", "host"]
                    ):
                        out.append((f"{path.relative_to(ROOT.parent)}:{node.name}", node))
    return out


def _declares_frame(cls: ast.ClassDef) -> bool:
    for item in cls.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == "frame":
            return True
        if isinstance(item, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "frame" for t in item.targets):
            return True
        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name) and item.target.id == "frame":
            return True
    return False


def test_the_scan_finds_the_modes():
    names = {n.split(":")[1] for n, _ in _modes()}
    assert {"Hold", "Follow", "Go", "Balance", "ScriptRun"} <= names, names


def test_every_mode_declares_whether_it_takes_frames():
    missing = [n for n, cls in _modes() if not _declares_frame(cls)]
    assert not missing, f"modes with no `frame` (None if it takes no camera frames): {missing}"


def test_a_frame_during_a_go_is_not_the_hosts_death():
    from host.served.realmove import Go

    assert Go(plan=None).frame is None
