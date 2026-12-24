"""The tests that ran green on a branch, in a cloud session or in an earlier ship, so that tools/ship.sh does not run them again.

In the session, on the branch's commit (nothing uncommitted), one shard per session:

    uv run python -m source.cloudgreen run <branch> [--shard i/k] [-j 4] [--base origin/main]

runs the files the branch reaches (source/affected.py, the gate's own selection; the timing files stay with `jobdesk timing`), each with
tools/test-one.sh, and pushes the result as one commit on top of the tested one: cloud/green-<branch>-<i>of<k>, holding one JSON file (FILE below). A red file
runs once more, alone, as in the gate. On the Mac, ship.sh keeps what it ran green itself, so that a ship refused for one red file does not pay for the others again:

    uv run python -m source.cloudgreen note <branch> <green test files>     # refs/ship-green/<branch>/gate, in this repository only

and asks, before it runs anything:

    uv run python -m source.cloudgreen left <branch> <test files>

prints the files still to run here: those with no green in either, those with a test the session skipped (macOS only, a tool it lacks),
and those that what changed since the tested commit reaches. A verdict is about code, not about a commit's name: after a rebase
the same tree needs nothing, a main that moved on needs only what its changes reach, and one that changed the daemon or the firmware needs all."""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .affected import DEPTH, git, select
from .closure import ROOT

# What the emulated machine runs besides Python: sp2-daemon and the G474 core. source/affected.py has no edge from a test to them (#1925), so a
# change here may reach any file and nothing tested before it stays green.
BUILT = ("rtcore/", "firmware/g474/", "rust-toolchain.toml")

SCHEMA = "sp2.cloudgreen/1"
FILE = "GREEN.json"
KEPT = "refs/ship-green"  # the gate's own verdicts, one ref per branch, never pushed
TIMING = re.compile(r"^pytestmark = pytest\.mark\.timing", re.M)  # tools/ship.sh sends these files to `jobdesk timing`


def ref(branch: str, shard: str = "*") -> str:
    return f"cloud/green-{branch}-{shard}"


def count(junit: Path) -> tuple[int, int]:
    """(tests that ran, tests skipped) of one pytest run; (0, 0) when it left no report."""
    if not junit.is_file():
        return 0, 0
    suites = list(ET.parse(junit).getroot().iter("testsuite"))
    total = sum(int(s.get("tests", 0)) for s in suites)
    skipped = sum(int(s.get("skipped", 0)) for s in suites)
    return total - skipped, skipped


def one(file: str) -> dict:
    """The verdict on one test file: {"rc", "ran", "skipped", "s"}, with its last lines when it is red."""
    env = {"SP2_NO_JOBDESK": "cloud session: no jobdesk", **os.environ}
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory() as d:
        junit = Path(d) / "junit.xml"
        p = subprocess.run(
            ["sh", "tools/test-one.sh", file, f"--junitxml={junit}"], cwd=ROOT, env=env, capture_output=True, text=True
        )
        ran, skipped = count(junit)
    out = {"rc": p.returncode, "ran": ran, "skipped": skipped, "s": round(time.monotonic() - t0, 1)}
    return out | ({"tail": (p.stdout + p.stderr)[-3000:]} if p.returncode else {})


def green(v: dict) -> bool:
    """Whether the file needs no run elsewhere: every test in it ran and passed. (The gate's own verdict has no counts: it ran where the gate runs.)"""
    return v["rc"] == 0 and v.get("ran", 1) > 0 and v.get("skipped", 0) == 0


def on_head(verdict: dict, title: str) -> str:
    """A commit on top of HEAD that holds `verdict` as FILE. The checkout and its index stay as they are."""
    blob = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=ROOT,
        input=json.dumps(verdict, indent=1, sort_keys=True) + "\n",
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(d) / "index")}

        def at(*args: str) -> str:
            return subprocess.run(
                ["git", *args], cwd=ROOT, env=env, capture_output=True, text=True, check=True
            ).stdout.strip()

        at("read-tree", "HEAD")
        at("update-index", "--add", "--cacheinfo", f"100644,{blob},{FILE}")
        return at("commit-tree", at("write-tree"), "-p", "HEAD", "-m", title)


def publish(branch: str, shard: str, verdict: dict) -> str:
    commit = on_head(verdict, f"green: {branch} {shard}")
    git("push", "--force", "origin", f"{commit}:refs/heads/{ref(branch, shard)}")
    return commit


def judged(files: dict[str, dict]) -> dict:
    return {
        "schema": SCHEMA,
        "commit": git("rev-parse", "HEAD").strip(),
        "machine": f"{sys.platform}-{platform.machine()}",
        "files": files,
    }


def note(branch: str, tests: list[str]) -> None:
    """Keeps that the gate ran `tests` green at HEAD, in place of what it kept for `branch` before; drops what it kept for branches that are gone."""
    kept = git("for-each-ref", "--format=%(refname)", KEPT).split()
    alive = set(git("for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads").split())
    for name in kept:
        if name.removeprefix(f"{KEPT}/").removesuffix("/gate") not in alive:
            git("update-ref", "-d", name)
    git("update-ref", f"{KEPT}/{branch}/gate", on_head(judged({t: {"rc": 0} for t in tests}), f"green: {branch} gate"))


def is_red(v: dict) -> bool:
    return v["rc"] not in (0, 5)  # 5: pytest collected nothing, the file holds only timing tests


def judge(tests: list[str], jobs: int) -> dict[str, dict]:
    """The verdict on each file. A red one runs once more, alone; one that passes then keeps its first output as "red_once"."""
    files: dict[str, dict] = {}
    with ThreadPoolExecutor(jobs) as pool:
        for f, v in zip(tests, pool.map(one, tests), strict=True):
            files[f] = v
            print(f"{'RED' if is_red(v) else 'ok '} {f} {v['s']} s, {v['skipped']} skipped", flush=True)
    for f in [f for f, v in files.items() if is_red(v)]:
        first, files[f] = files[f], one(f)
        if not is_red(files[f]):
            files[f]["red_once"] = first["tail"]
        print(f"{'RED twice' if is_red(files[f]) else 'ok on its rerun'} {f}", flush=True)
    return files


def run(branch: str, shard: str, jobs: int, base: str) -> int:
    if git("status", "--porcelain").strip():
        sys.exit("cloudgreen: uncommitted changes: a verdict is about a commit. Commit them, then run again")
    i, k = (int(x) for x in shard.split("/"))
    if not 1 <= i <= k:
        sys.exit(f"cloudgreen: --shard {shard}: i/k with 1 <= i <= k")
    reached = [f for f in select(f"{base}..HEAD", depth=DEPTH) if not TIMING.search((ROOT / f).read_text())]
    mine = reached[i - 1 :: k]
    print(f"cloudgreen: {len(mine)} of the {len(reached)} files {branch} reaches, {jobs} at a time", flush=True)
    files = judge(mine, jobs)
    red = sorted(f for f, v in files.items() if is_red(v))
    at = publish(branch, f"{i}of{k}", judged(files))
    print(
        f"cloudgreen: {len(files) - len(red)} not red, {len(red)} red {red}; pushed {ref(branch, f'{i}of{k}')} {at[:9]}"
    )
    return 1 if red else 0


def verdicts(branch: str) -> list[tuple[str, dict]]:
    """(the tested commit, its verdict) of every shard fetched for `branch`, and of the gate's own last run."""
    names = git(
        "for-each-ref", "--format=%(refname)", f"refs/remotes/origin/{ref(branch)}", f"{KEPT}/{branch}/gate"
    ).split()
    found = []
    for name in names:
        v = json.loads(git("show", f"{name}:{FILE}"))
        tested = git("rev-parse", f"{name}^").strip()
        if v.get("schema") != SCHEMA or v["commit"] != tested:
            sys.exit(f"cloudgreen: {name} is not a verdict on its own parent commit: delete the ref, or run it again")
        found.append((tested, v))
    return found


def reached_since(tested: str, tests: list[str]) -> set[str]:
    """Those of `tests` that what changed between the tested commit and HEAD can reach."""
    moved = git("diff", "--name-only", "--no-renames", f"{tested}..HEAD").splitlines()
    if any(f.startswith(BUILT) for f in moved):
        return set(tests)
    return set(select(f"{tested}..HEAD", depth=DEPTH)) if moved else set()


def left(branch: str, tests: list[str]) -> list[str]:
    """`tests` without those that ran green on this branch and nothing since has touched."""
    done: set[str] = set()
    since: dict[str, set[str]] = {}
    for tested, v in verdicts(branch):
        if tested not in since:
            since[tested] = reached_since(tested, tests)
        done |= {f for f, r in v["files"].items() if green(r)} - since[tested]
    return [t for t in tests if t not in done]


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m source.cloudgreen", description=__doc__)
    sub = p.add_subparsers(dest="verb", required=True)
    r = sub.add_parser("run", help="in a cloud session: run a shard of the reached tests and push the verdict")
    r.add_argument("branch")
    r.add_argument("--shard", default="1/1")
    r.add_argument("-j", type=int, default=os.cpu_count() or 1)
    r.add_argument("--base", default="origin/main")
    n = sub.add_parser("note", help="in ship.sh: these files ran green here, at HEAD")
    n.add_argument("branch")
    n.add_argument("tests", nargs="*")
    w = sub.add_parser("left", help="in ship.sh: which of these files still have to run here")
    w.add_argument("branch")
    w.add_argument("tests", nargs="*")
    a = p.parse_args(argv)
    if a.verb == "run":
        return run(a.branch, a.shard, a.j, a.base)
    if a.verb == "note":
        note(a.branch, a.tests)
        return 0
    rest = left(a.branch, a.tests)
    print(f"cloudgreen: {len(a.tests) - len(rest)} of {len(a.tests)} files are green already", file=sys.stderr)
    print("\n".join(rest))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
