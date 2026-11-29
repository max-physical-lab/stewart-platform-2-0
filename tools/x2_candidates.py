"""tools/x2_candidates.py <ref> [--all <file>...]: the X2-blocked candidate tests at a git ref, one `tests/file.py::test_name` per line
(--all: every test in the named files instead).

A test is a candidate when its body calls the simulator (a Plant, World, emulator, Live, SimMachine, shadow or the sim's
stream/shake/balance builders): the stale-assets gate (balance/fresh.py check_fresh) runs when a Plant is built, so every such
test is blocked by X2 until the stamp. A superset of the blocked ones (the rerun reports which pass). Reads git objects only,
so the ref is any commit: `tools/x2-rerun.sh` resolves its lane's tip at run time."""

from __future__ import annotations

import ast
import re
import subprocess
import sys

CALL = re.compile(
    r"(\b(Plant|plant_of|plant_of_applied|World|world_of|EmuProcess|emu_server|Emulator|SimMachine|Live|Shadow|"
    r"balance_at|hold_at|shake|stream|stream_marked|tap_trace|refit_world|check_fresh|hidden_for|"
    r"emulator_up|real_session|Session\.open|build_machine|machine_of)\s*\(|\bsim\.(World|shake|stream|hold_at|balance_at|plant_of)|"
    r"\bemulator\b|\bSP2_SHADOW\b|\bemu=|\bemu\b)"
)


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def test_files(ref: str) -> list[str]:
    names = _git("ls-tree", "-r", "--name-only", ref, "tests").split()
    return [p for p in names if p.endswith(".py") and p.rsplit("/", 1)[-1].startswith("test_")]


def candidates(ref: str, path: str) -> list[str]:
    src = _git("show", f"{ref}:{path}")
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    out = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
            if CALL.search(ast.get_source_segment(src, node) or ""):
                out.append(node.name)
    return sorted(set(out))


def all_tests(ref: str, path: str) -> list[str]:
    src = _git("show", f"{ref}:{path}")
    return [n.name for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name.startswith("test_")]


def main(argv: list[str]) -> int:
    ref = argv[1] if len(argv) > 1 else "HEAD"
    if len(argv) > 2 and argv[2] == "--all":  # every test in the named files (a lane's extra list): tools/x2-rerun.sh
        for p in argv[3:]:
            for t in all_tests(ref, p):
                print(f"{p}::{t}")
        return 0
    for p in test_files(ref):
        for t in candidates(ref, p):
            print(f"{p}::{t}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
