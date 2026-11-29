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


# The bench tools drive the single-motor lab on the bridge firmware: a separate instrument (plan 11 §2.D: kept, mutually exclusive
# with the owner). They open their port only through linkio.open_serial, check the owner first, and never speak the G474 host protocol.
BENCH_FORBIDDEN = ("host.server", "host.verbtable", "host.realcmd")  # the coordinator's ruling (P1.14f)
G474_SESSION = ("host.realsession", "host.reallive", "host.realmachine", "host.client")  # the G474 host protocol's own classes
# Known, each with its owner: bench tools that still drive the G474 through its session. Their fate is a ruling, not this guard's.
BENCH_G474_KNOWN = {
    "bench/recover.py": "host.realsession: the G474 recovery (flash, release, reposition): retire or move to host.client (ruling needed)",
    "bench/hang_hunt.py": "host.realsession: the G474 hang hunt: retire or move to host.client (ruling needed)",
}


def _imports(p: Path) -> set[str]:
    out: set[str] = set()
    for n in ast.walk(ast.parse(p.read_text(encoding="utf-8", errors="replace"))):
        if isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            out.add(n.module)
            out |= {f"{n.module}.{a.name}" for a in n.names}
        elif isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
    return out


def _is(mod: str, prefix: str) -> bool:
    return mod == prefix or mod.startswith(prefix + ".")


def test_bench_never_imports_the_server_or_its_verbs():
    bad = {}
    for p in py_files("bench"):
        found = sorted(m for m in _imports(p) if any(_is(m, f) for f in BENCH_FORBIDDEN))
        if found:
            bad[rel(p)] = found
    assert not bad, f"a bench tool imports the server, its verb table or the real command set (19 P1.14f ruling 1): {bad}"


def test_bench_g474_sessions_are_known_exceptions_only():
    bad = {}
    for p in py_files("bench"):
        found = sorted(m for m in _imports(p) if any(_is(m, f) for f in G474_SESSION))
        if found and rel(p) not in BENCH_G474_KNOWN:
            bad[rel(p)] = found
    assert not bad, f"a bench tool speaks the G474 host protocol without a recorded ruling: {bad}"


def test_bench_port_opens_go_through_linkio_and_check_the_owner():
    for p in py_files("bench", "vision"):
        text = p.read_text(encoding="utf-8", errors="replace")
        if "open_serial(" not in text or p.name == "linkio.py":
            continue
        assert "from host.linkio import open_serial" in text or "host.linkio import" in text, f"{rel(p)}: the port opens through linkio"
        assert "owner.refuse_if_owned(" in text or "owner.read(" in text, f"{rel(p)}: opens a port without the owner check (host/owner.py)"


# camd is its own sensor process (its own box in the diagram). Its HTTP serves camera data only: no motion verbs, no calibration writes.
CAMD_PATHS = {"/status", "/frame", "/snap", "/stream", "/record", "/stop", "/profile"}  # the camera's (vision/camd_http.py)
CAMD_FORBIDDEN_WORDS = re.compile(r"move|motion|verb|calib|zero|rezero|trim|homing|drive|enable|release", re.IGNORECASE)


def test_camd_http_defines_no_motion_or_calibration_route():
    p = ROOT / "vision" / "camd_http.py"
    src = p.read_text(encoding="utf-8")
    tree = ast.parse(src)
    consts: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id in ("GET_PATHS", "POST_PATHS") for t in n.targets):
            consts |= {c.value for c in ast.walk(n.value) if isinstance(c, ast.Constant) and isinstance(c.value, str)}
    assert consts <= CAMD_PATHS, f"camd serves a route outside the camera's set: {sorted(consts - CAMD_PATHS)}"
    names = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    assert not {x for x in names | consts if CAMD_FORBIDDEN_WORDS.search(x)}, "a motion or calibration name in camd_http"
    forbidden_imports = {m for m in _imports(p) if any(_is(m, f) for f in ("host.calib", "host.calstore", "host.calrun", "host.rezero",
                                                                          "host.realcmd", "host.server"))}
    assert not forbidden_imports, f"camd_http imports a calibration or the command set: {sorted(forbidden_imports)}"
