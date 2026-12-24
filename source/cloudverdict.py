"""The verdicts on a branch, kept in git: which of its tests, and whether its push gate, ran green on which commit.

A verdict is one commit on top of the tested one that adds a JSON file (FILE), pushed as cloud/green-<branch>-<9 digits of the commit>-<share>
(a share is `lint` or <i>of<k>, with the time it was asked before it when it is one of a plan on cloud/gate):

    commit   the tested commit, again
    base     the commit of main it was judged from: the push gate looks at what the branch has beside it
    parts    one record per process: {"file", "rc", "s", "peak", "part": it ran only some of the file, "red_once", "tail"} and what
             tests/part.py or tests/part.mjs wrote: which tests the file has, which passed, what each cost
    claim    instead of parts: {"by", "until"}, the machine that is running the share and the time after which another one may take it
    broken   instead of parts: the last lines of a machine that could not run anything
    files    instead of parts: whole files tools/ship.sh ran green on a Mac (refs/ship-green/<branch>/gate, never pushed)

A verdict is about code, not about a commit's name: after a rebase the same tree needs nothing, and a main that moved on needs only what
its changes reach. Only the last run counts: one that was red voids every green one before it, on whatever commit that was. The push gate
judges a branch's own commits and the merge queue judges it again on the rebased tree, so its verdict holds as long as those commits say and
change the same (changes), and those it judged below them, a branch this one was stacked on, are on main as they were."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from functools import cache
from pathlib import Path

from . import pages
from .affected import DEPTH, git, select
from .closure import ROOT
from .cloudplan import LINT, ran

SCHEMA = "sp2.cloudgreen/2"
FILE = "GREEN.json"
KEPT = "refs/ship-green"  # the verdicts of ship itself, one ref per branch, never pushed
FETCHED = "refs/remotes/origin/"
PLAIN = re.compile(r"[\w./-]+(::\w+)+")  # <file>::<test>, as a shell takes it: no space, no pattern, no option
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


def _pushed(commit: str, name: str, *how: str) -> bool:
    command = ["git", "-c", "core.hooksPath=/dev/null", "push", "-q", *how, "origin", f"{commit}:refs/heads/{name}"]
    return subprocess.run(command, cwd=ROOT, capture_output=True).returncode == 0


def push(commit: str, name: str, instead_of: str | None = None) -> bool:
    """Whether origin's branch `name` is `commit` now. `instead_of`: only if the branch still is that commit ("": only if there is none); the
    server decides between two machines that push at once."""
    return _pushed(
        commit, name, "--force" if instead_of is None else f"--force-with-lease=refs/heads/{name}:{instead_of}"
    )


def push_own(commit: str, branch: str) -> bool:
    """push() for a branch of commits someone wrote, rewritten ones too: not over a commit that this repository's `branch` never had."""
    return _pushed(commit, branch, f"--force-with-lease=refs/heads/{branch}", "--force-if-includes")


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
    """(the tested commit, its verdict) of every share fetched for `branch`, and of ship's own last run, oldest first."""
    mine = [n for n, of, _, _ in fetched() if of == branch] + [f"{KEPT}/{branch}/gate"]
    names = git("for-each-ref", "--sort=committerdate", "--format=%(refname)", *mine).split()
    return [found for n in names if (found := read(n))]


def is_red(r: dict) -> bool:
    return r["rc"] not in (
        (0,) if r["file"] == LINT else (0, 5)
    )  # 5: pytest had nothing to run, as in a file of timing tests


def records(found: list[tuple[str, dict]]) -> dict[str, dict[str, list[dict]]]:
    """tested commit -> file -> the records of its runs there."""
    out: dict[str, dict[str, list[dict]]] = {}
    for tested, v in found:
        for r in v.get("parts", ()):
            out.setdefault(tested, {}).setdefault(r["file"], []).append(r)
    return out


def rest(file: str, runs: list[dict | None]) -> list[str] | None:
    """What still has to run of `file` after `runs`, all on one commit and none red (None: ship ran the whole file): nothing, or the tests
    that a machine skipped, or the file again when it skipped them all or a name is not PLAIN. None: they are not the whole file."""
    if None in runs:
        return []
    if (of := ran([r for r in runs if r])) is None:
        return None
    passed, skipped = of
    return sorted(skipped) if not skipped or (passed and all(map(PLAIN.fullmatch, skipped))) else [file]


def green(file: str, runs: list[tuple[str, dict | None]]) -> dict[str, list[str]]:
    """commit -> rest(), for the commits on which no test of `file` is red or missing by its runs, oldest first, each (the tested commit, its
    record or None): what ran before the last red run, on whatever commit that was, does not count."""
    last_red = max((i for i, (_, r) in enumerate(runs) if r and is_red(r)), default=-1)
    since: dict[str, list[dict | None]] = {}
    for tested, r in runs[last_red + 1 :]:
        since.setdefault(tested, []).append(r)
    return {tested: left_ for tested, by in since.items() if (left_ := rest(file, by)) is not None}


@cache
def reached_since(tested: str) -> frozenset[str]:
    """The test files that what changed between the tested commit and HEAD can reach."""
    span = f"{tested}..HEAD"
    return frozenset([*select(span, depth=DEPTH), *pages.reached(span)] if git("diff", "--name-only", span) else ())


def left(branch: str, tests: list[str], cloud: bool = False) -> list[str]:
    """`tests` without those that ran green on this branch and nothing since has touched; of one that ran green but for tests the machine
    skipped (macOS only, a tool it lacks), these. `cloud`: what is left for a cloud machine, so without those: it skips them again."""
    runs: dict[str, list[tuple[str, dict | None]]] = {t: [] for t in tests}
    for tested, v in verdicts(branch):
        for file, r in [(r["file"], r) for r in v.get("parts", ())] + [(f, None) for f in v.get("files", ())]:
            if file in runs:
                runs[file].append((tested, r))
    out = []
    for file, of in runs.items():
        best = None
        for tested, some in reversed(green(file, of).items()):  # the newest first: often HEAD's own tree
            fewer = best is None or (not cloud and len(some) < len(best))
            if fewer and file not in reached_since(tested):  # (seconds, for a commit whose tree is another)
                best = some
        out += [file] if best is None else [] if cloud else best
    return out


def changes(base: str, tip: str) -> list[tuple[bytes, bytes | None]]:
    """What each of the commits base..tip says and the id of what it changes, whatever `base` is."""
    span = f"{base}..{tip}"

    def said(*args: str, text: bytes | None = None) -> bytes:
        return subprocess.run(["git", *args], cwd=ROOT, input=text, capture_output=True, check=True).stdout

    log = ("log", "--reverse", "--no-renames", "--no-ext-diff", "--no-textconv")
    ids = said("patch-id", "--verbatim", text=said(*log, "-p", "--binary", "--full-index", span))
    patch = {
        commit: of for of, commit in (line.split() for line in ids.splitlines())
    }  # (none for a commit that changes nothing)
    words = said(*log, "--format=%H%x00%B%x00", span).split(b"\0")
    return [(body, patch.get(commit.strip())) for commit, body in zip(words[::2], words[1::2], strict=False)]


def lint_verdict(branch: str) -> tuple[str, dict] | None:
    """(the tested commit, the newest record) of the push gate on the commits HEAD has beside origin/main, all of them, as the last ones it
    judged; what it judged below them has landed. None when there is none."""
    base = git("merge-base", "HEAD", "origin/main").strip()
    mine = changes(base, "HEAD")
    for tested, v in reversed(verdicts(branch)):
        for r in v.get("parts", ()):
            if r["file"] == LINT and (judged := changes(v["base"], tested))[-len(mine) :] == mine:
                landed = changes(v["base"], base)
                if all(c in landed for c in judged[: len(judged) - len(mine)]):
                    return tested, r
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
