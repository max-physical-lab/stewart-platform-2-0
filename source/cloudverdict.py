"""The verdicts on a branch, kept in git: which of its tests, and whether its push gate, ran green on which commit.

A verdict is one commit on top of the tested one that adds a JSON file (FILE), pushed as cloud/green-<branch>-<9 digits of the commit>-<share>
(a share is `lint` or <i>of<k>, with the time it was asked before it when it is one of a plan on cloud/gate):

    commit   the tested commit, again
    parts    one record per process: {"file", "rc", "s", "peak", "part": it ran only some of the file, "red_once", "tail"} and what
             tests/part.py wrote: which tests the file has, which passed, what each cost
    claim    instead of parts: {"by", "until"}, the machine that is running the share and the time after which another one may take it
    broken   instead of parts: the last lines of a machine that could not run anything
    files    instead of parts: whole files tools/ship.sh ran green on a Mac (refs/ship-green/<branch>/gate, never pushed)

A verdict is about code, not about a commit's name: after a rebase the same tree needs nothing, a main that moved on needs only what its
changes reach, and one that changed the daemon or the firmware needs all. The push gate judges a branch's own commits and the merge queue
judges it again on the rebased tree, so its verdict holds as long as those commits say and change the same (change_id)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from .affected import DEPTH, git, select
from .closure import ROOT
from .cloudplan import LINT, complete

# What the emulated machine runs besides Python: sp2-daemon and the G474 core. source/affected.py has no edge from a test to them (#1925), so a
# change here may reach any file and nothing tested before it stays green.
BUILT = ("rtcore/", "firmware/g474/", "rust-toolchain.toml")

SCHEMA = "sp2.cloudgreen/2"
FILE = "GREEN.json"
KEPT = "refs/ship-green"  # the verdicts of ship itself, one ref per branch, never pushed
FETCHED = "refs/remotes/origin/"
SHARE = re.compile(r"cloud/green-(.+)-([0-9a-f]{9})-((?:\d+-)?\d+of\d+|lint|broken\w+)$")  # branch, commit, share


def ref(branch: str, commit: str, share: str) -> str:
    return f"cloud/green-{branch}-{commit[:9]}-{share}"


def commit_files(files: dict[str, str], title: str, on: str | None = None) -> str:
    """A commit that holds `files` (path -> text): on top of the commit `on`, whose other files it keeps, or with nothing else and no
    parent. The checkout and its index stay as they are."""
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(d) / "index")}

        def at(*args: str, text: str | None = None) -> str:
            return subprocess.run(
                ["git", *args], cwd=ROOT, env=env, input=text, capture_output=True, text=True, check=True
            ).stdout.strip()

        at("read-tree", on or "--empty")
        for path, text in files.items():
            at("update-index", "--add", "--cacheinfo", f"100644,{at('hash-object', '-w', '--stdin', text=text)},{path}")
        return at("commit-tree", at("write-tree"), *(("-p", on) if on else ()), "-m", title)


def verdict(commit: str, title: str, **what) -> str:
    """The commit that says `what` about `commit`."""
    body = {"schema": SCHEMA, "commit": commit, **what}
    return commit_files({FILE: json.dumps(body, indent=1, sort_keys=True) + "\n"}, title, on=commit)


def push(commit: str, name: str, instead_of: str | None = None) -> bool:
    """Whether origin's branch `name` is `commit` now. `instead_of`: only if the branch still is that commit ("": only if there is none); the
    server decides between two machines that push at once."""
    how = "--force" if instead_of is None else f"--force-with-lease=refs/heads/{name}:{instead_of}"
    p = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "push", "-q", how, "origin", f"{commit}:refs/heads/{name}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    return p.returncode == 0


def remove(gone: list[str]) -> None:
    """Deletes branches of origin. One that another machine deleted first is no error, and what stays is deleted the next time."""
    subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "push", "-q", "origin", "--delete", *gone],
        cwd=ROOT,
        capture_output=True,
    )


def read(name: str) -> tuple[str, dict] | None:
    """(the tested commit, the verdict) that the ref `name` holds; None, said on stderr, for one that an older version of this tool wrote."""
    v = json.loads(git("show", f"{name}:{FILE}"))
    if v.get("schema") != SCHEMA:
        print(f"cloudgreen: {name} is of another version ({v.get('schema')}): not counted", file=sys.stderr)
        return None
    tested = git("rev-parse", f"{name}^").strip()
    if v["commit"] != tested:
        sys.exit(f"cloudgreen: {name} is not a verdict on its own parent commit: delete the ref, or run it again")
    return tested, v


def fetched() -> list[tuple[str, str, str, str]]:
    """(ref, branch, commit, share) of every verdict fetched from origin, oldest first."""
    names = git("for-each-ref", "--sort=committerdate", "--format=%(refname)", f"{FETCHED}cloud/").split()
    return [(n, m[1], m[2], m[3]) for n in names if (m := SHARE.fullmatch(n.removeprefix(FETCHED)))]


def verdicts(branch: str) -> list[tuple[str, dict]]:
    """(the tested commit, its verdict) of every share fetched for `branch`, and of ship's own last run."""
    names = [n for n, of, _, _ in fetched() if of == branch]
    names += git("for-each-ref", "--format=%(refname)", f"{KEPT}/{branch}/gate").split()
    return [found for n in names if (found := read(n))]


def is_red(r: dict) -> bool:
    return r["rc"] not in (0, 5)  # 5: pytest had nothing to run, as in a file of timing tests


def records(found: list[tuple[str, dict]]) -> dict[str, dict[str, list[dict]]]:
    """tested commit -> file -> the records of its runs there."""
    out: dict[str, dict[str, list[dict]]] = {}
    for tested, v in found:
        for r in v.get("parts", ()):
            out.setdefault(tested, {}).setdefault(r["file"], []).append(r)
    return out


def green(runs: list[dict], or_skipped: bool = False) -> bool:
    """Whether these runs of one file on one commit, oldest first, leave nothing to run elsewhere: since the last red one every test the file
    has passed."""
    last_red = max((i for i, r in enumerate(runs) if is_red(r)), default=-1)
    return complete(runs[last_red + 1 :], or_skipped)


def reached_since(tested: str, tests: list[str]) -> set[str]:
    """Those of `tests` that what changed between the tested commit and HEAD can reach."""
    moved = git("diff", "--name-only", "--no-renames", f"{tested}..HEAD").splitlines()
    if any(f.startswith(BUILT) for f in moved):
        return set(tests)
    return set(select(f"{tested}..HEAD", depth=DEPTH)) if moved else set()


def left(branch: str, tests: list[str], cloud: bool = False) -> list[str]:
    """`tests` without those that ran green on this branch and nothing since has touched. `cloud`: what is left for a cloud machine, so without
    those of which it ran all it can: a test it skipped once (macOS only, a tool it lacks) it skips again."""
    found = verdicts(branch)
    ran = {tested: {f for f, runs in by.items() if green(runs, cloud)} for tested, by in records(found).items()}
    for tested, v in found:
        ran.setdefault(tested, set()).update(v.get("files", ()))
    done = set().union(*(files - reached_since(tested, tests) for tested, files in ran.items() if files & set(tests)))
    return [t for t in tests if t not in done]


def change_id(tip: str) -> str:
    """One word for what the commits of `tip` that origin/main does not have say and change, whatever main they stand on."""
    span = f"{git('merge-base', tip, 'origin/main').strip()}..{tip}"

    def said(*args: str, text: bytes | None = None) -> bytes:
        return subprocess.run(["git", *args], cwd=ROOT, input=text, capture_output=True, check=True).stdout

    log = ("log", "--reverse", "--no-renames", "--no-ext-diff", "--no-textconv")
    ids = said("patch-id", "--verbatim", text=said(*log, "-p", "--binary", "--full-index", span))
    whole = b"".join([said(*log, "--format=%B%x00", span), *(line.split()[0] for line in ids.splitlines())])
    return hashlib.sha256(whole).hexdigest()


def lint_verdict(branch: str) -> dict | None:
    """The newest record of the push gate on the commits HEAD has; None when it did not judge them."""
    now = change_id("HEAD")
    for tested, by in reversed(records(verdicts(branch)).items()):
        if LINT in by and change_id(tested) == now:
            return by[LINT][-1]
    return None


def note(branch: str, tests: list[str]) -> None:
    """Keeps that ship ran `tests` green at HEAD, in place of what it kept for `branch` before; drops what it kept for branches that are gone."""
    kept = git("for-each-ref", "--format=%(refname)", KEPT).split()
    alive = set(git("for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads").split())
    for name in kept:
        if name.removeprefix(f"{KEPT}/").removesuffix("/gate") not in alive:
            git("update-ref", "-d", name)
    head = git("rev-parse", "HEAD").strip()
    git("update-ref", f"{KEPT}/{branch}/gate", verdict(head, f"green: {branch} gate", files=tests))
