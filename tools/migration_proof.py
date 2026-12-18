"""CLAUDE.md rule 11, the proof half: every mapped test of a migration (docs/parity/<name>.json) passes. `jobdesk parity-proof` runs it.

`python -m tools.migration_proof [base] [--full]`. The static gate (tools/migration_gate.py, in lint) already checks that each mapped test
exists and names the real daemon's spawner; this runs them. It runs the migrations the diff touches (a file of the migration, one of its
mapped tests' files, its switch), each migration on its transition to done or retired, or all of them with --full (the daily report). A
Python test passes when pytest exits 0 on its node id and it spawned sp2-daemon (tools/spawn_witness.py: naming the spawner is not running
it, #1292); a Rust test when `cargo test` with its name exits 0 and runs at least one test. The runs are gate
runs (SP2_STAGED=1, as lint's are: tests/conftest.py), inside a jobdesk task, which is what pytest needs.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from tools.migration_gate import ROOT, TERMINAL, git, specs
from tools.spawn_witness import ENV as WITNESS

# This checkout (the tools and host/ the witness plugin imports), whatever ROOT the proof runs its tests in.
HERE = Path(__file__).resolve().parent.parent

PASSED = re.compile(r"test result: ok\. (\d+) passed")
TAIL = 40  # the last lines of a failing run, printed


def mapped_tests(spec: dict[str, Any]) -> list[str]:
    items = spec.get("items")
    if not isinstance(items, list):
        return []
    return [
        i["test"]
        for i in items
        if isinstance(i, dict) and i.get("status") == "mapped" and isinstance(i.get("test"), str)
    ]


def _files(spec: dict[str, Any]) -> set[str]:
    out = {p for key in ("old_paths", "new_paths") for p in spec.get(key, []) if isinstance(p, str)}
    switch = spec.get("switch")
    if isinstance(switch, dict) and isinstance(switch.get("file"), str):
        out.add(switch["file"])
    return out | {t.partition("::")[0] for t in mapped_tests(spec)}


def selected(
    old: dict[str, dict[str, Any] | None],
    new: dict[str, dict[str, Any] | None],
    touched: set[str],
    full: bool,
) -> list[str]:
    """The migrations whose mapped tests this diff must prove: all with full, each that turns terminal (done or retired), each the diff touches."""
    out: list[str] = []
    for rel, spec in new.items():
        if spec is None:
            continue
        turned = spec.get("state") in TERMINAL and (old.get(rel) or {}).get("state") not in TERMINAL
        if full or turned or rel in touched or _files(spec) & touched:
            out.append(rel)
    return out


def _tail(text: str) -> str:
    return "\n".join(text.splitlines()[-TAIL:])


def unspawned(nodes: list[str], spawns: dict[str, int]) -> list[str]:
    """The mapped nodes that ran no test spawning sp2-daemon: each instance of a parametrized one must spawn it, and one that did not run
    at all is not proved either."""
    out = []
    for node in nodes:
        ran = {k: n for k, n in spawns.items() if k == node or k.startswith(node + "[")}
        if not ran or not all(ran.values()):
            out.append(node)
    return out


def _python(nodes: list[str]) -> str | None:
    """pytest on the mapped Python tests, with tools/spawn_witness.py counting the sp2-daemon spawns of each (#1292): a test that passes
    without one proves no behaviour of the new side."""
    if not nodes:
        return None
    with tempfile.TemporaryDirectory(prefix="sp2-proof-") as tmp:
        witness = Path(tmp) / "spawns.json"
        run = subprocess.run(
            ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider", "-p", "tools.spawn_witness", *nodes],
            cwd=ROOT,
            env={**os.environ, "SP2_STAGED": "1", WITNESS: str(witness), "PYTHONPATH": str(HERE)},
            capture_output=True,
            text=True,
        )
        if run.returncode != 0:
            return f"pytest exits {run.returncode} on {len(nodes)} mapped Python test(s):\n" + _tail(
                run.stdout + run.stderr
            )
        if not witness.is_file():
            return f"tools/spawn_witness.py wrote no record of the {len(nodes)} mapped Python test(s): the proof cannot say they ran the daemon"
        spawns = json.loads(witness.read_text())
    return (
        "\n".join(
            f"{node} passed without spawning sp2-daemon (RtDaemonProcess): it proves no behaviour of the new side"
            for node in unspawned(nodes, spawns)
        )
        or None
    )


def _cargo() -> tuple[str, dict[str, str]] | None:
    """cargo's path, and an environment with its directory first on PATH (rustc is found by name there).
    None on a node without cargo: the lint's rule (tools/rust_toolchain_check.sh, #1283), a skipped proof is not a pass."""
    found = shutil.which("cargo") or os.path.expanduser("~/.cargo/bin/cargo")
    if not os.access(found, os.X_OK):
        return None
    path = os.pathsep.join([os.path.dirname(found), os.environ.get("PATH", "")])
    return found, {**os.environ, "PATH": path}


def _rust(spec: str) -> str | None:
    file, _, name = spec.partition("::")
    parts = file.split("/")
    if len(parts) < 3 or parts[:2] != ["rtcore", "crates"]:
        return f"{spec}: a Rust proof lives under rtcore/crates/<crate>/"
    cargo = _cargo()
    if cargo is None:
        return (
            f"{spec}: no cargo on this node, so the Rust proof cannot run (a skipped proof is not a pass). "
            "fix: install rustup (https://rustup.rs) and the toolchain pinned in rust-toolchain.toml"
        )
    exe, env = cargo
    run = subprocess.run(
        [exe, "test", "--locked", "--manifest-path", "rtcore/Cargo.toml", "-p", parts[2], name],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    output = run.stdout + run.stderr
    ran = sum(int(n) for n in PASSED.findall(output))
    if run.returncode == 0 and ran > 0:
        return None
    return f"{spec}: cargo test exits {run.returncode}, {ran} test(s) passed:\n" + _tail(output)


def run(tests: list[str]) -> list[str]:
    """Each failing mapped test's report; empty when all pass."""
    py = [t for t in tests if t.partition("::")[0].endswith(".py")]
    rs = [t for t in tests if t.partition("::")[0].endswith(".rs")]
    return [m for m in [_python(py), *(_rust(t) for t in rs)] if m]


def main(argv: list[str]) -> int:
    full = "--full" in argv
    args = [a for a in argv if a != "--full"]
    try:
        base = args[0] if args else git(ROOT, "merge-base", "HEAD", "origin/main").strip()
        old, new = specs(ROOT, base), specs(ROOT, "HEAD")
        touched = set(git(ROOT, "diff", "--name-only", base, "HEAD").split())
    except subprocess.CalledProcessError as err:  # git refused: say so, do not pass
        print(f"parity-proof: git failed: {err.stderr}", file=sys.stderr)
        return 2
    rels = selected(old, new, touched, full)
    tests = [t for rel in rels if (spec := new.get(rel)) for t in mapped_tests(spec)]
    if not tests:
        print("parity-proof: no migration is touched: nothing to prove")
        return 0
    bad = run(tests)
    for message in bad:
        print(message)
    print(f"parity-proof: {len(tests)} mapped test(s) of {len(rels)} migration(s): {'FAILED' if bad else 'ok'}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
