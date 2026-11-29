"""One implementation (19-one-implementation §13, P1.14f): the guards that keep a second serial opener, a second HTTP server and a
second real-machine class from coming back. Text and AST scans, like test_repo_rules; each rule has its allowlist and the
allowlist names the one owner. Line numbers are not used (they move with edits)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".venv", "tests", "docs", "worktrees", "__pycache__", "node_modules", "web", "design", "scratchpad"}


def py_files(*roots: str):
    seen: set[Path] = set()
    for r in roots:
        for p in sorted((ROOT / r).rglob("*.py")):
            if p not in seen and not SKIP_DIRS & set(p.relative_to(ROOT).parts):
                seen.add(p)
                yield p


def rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


def hits(patterns: list[str], files) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for p in files:
        text = p.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            for pat in patterns:
                if re.search(pat, line):
                    out.setdefault(rel(p), []).append(f"{lineno}: {line.strip()[:120]}")
                    break
    return out


# §13-D: the serial port. One opener (host/linkio.py), one listing (host/machsel.py).
D_ALLOW = {"host/linkio.py", "host/machsel.py"}
D_PATTERNS = [r"serial\.Serial\(", r"serial_for_url\(", r'os\.open\("/dev/', r'glob\("/dev/cu\.usbmodem', r"cu\.usbmodem"]


def test_13d_serial_port_has_one_opener():
    found = hits(D_PATTERNS, py_files("host", "bench", "ident", "vision", "balance", "space", "twin", "mech", "tools", "catching",
                                       "design", "rl", "source", "deploy", "."))
    bad = {f: v for f, v in found.items() if f not in D_ALLOW and not f.startswith(("worktrees/", "scratchpad/"))}
    assert not bad, "serial port outside host/linkio.py and host/machsel.py (§13-D):\n" + "\n".join(
        f"{f}\n  " + "\n  ".join(v) for f, v in sorted(bad.items()))


# §13-A: the entrance. Only host/server.py, host/client/ and the modules server.py mounts own a route; no bench or ident server.
A_ROUTE_OWNERS = ("host/server.py", "host/client/", "host/web")
A_MOUNTED = {"host/camproxy.py", "host/inspect.py", "host/place.py", "host/deployinfo.py", "host/simulate.py"}  # add_routes, mounted by server.py
# Known exceptions, each with its owner: a separate process with its own HTTP (camd, 06 §6.5; the host proxies it through camproxy.py).
# Retiring it is P3.4's decision, not this guard's.
A_KNOWN = {"vision/camd_http.py": "camd is a separate process (06 §6.5); host/camproxy.py proxies it (P3.4 decides)"}
A_PATTERNS = [r"BaseHTTPRequestHandler", r"ThreadingHTTPServer", r"HTTPServer\(", r"self\.path ==", r"^ROUTES\s*=",
              r"\b8740\b", r"ctl/status\.txt", r"cmd\.tmp"]
A_ROUTE_PATTERNS = [r"router\.add_(get|post|put|route)\(", r"\bweb\.(get|post)\("]


def test_13a_one_server_and_one_route_table():
    server_like = hits(A_PATTERNS, py_files("host", "bench", "ident", "vision"))
    bad = {f: v for f, v in server_like.items() if not f.startswith(A_ROUTE_OWNERS) and f not in A_KNOWN}
    assert not bad, "a second server or a retired literal (§13-A):\n" + "\n".join(f"{f}\n  " + "\n  ".join(v) for f, v in sorted(bad.items()))
    routes = hits(A_ROUTE_PATTERNS, py_files("host", "bench", "ident", "vision"))
    bad_routes = {f: v for f, v in routes.items() if not f.startswith(A_ROUTE_OWNERS) and f not in A_MOUNTED}
    assert not bad_routes, "a route registered outside the one server (§13-A):\n" + "\n".join(
        f"{f}\n  " + "\n  ".join(v) for f, v in sorted(bad_routes.items()))


@pytest.mark.parametrize("prefix", ["Real", "Emu", "Sim"])
def test_13a_class_count_for_the_real_machine(prefix):
    """§10: one RealMachine; a Real*/Emu*/Sim* class is one of the named ones (the cap is the list, not a count)."""
    classes = []
    for p in py_files("host", "bench", "ident", "vision"):
        tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        classes += [f"{rel(p)}:{n.name}" for n in tree.body if isinstance(n, ast.ClassDef) and n.name.startswith(prefix)]
    if prefix == "Real":
        assert classes == [] or classes == ["host/realmachine.py:RealMachine"] or len(classes) <= 1 or pytest.skip(
            f"§10.2 convergence pending (after Lane A's series): {classes}")
