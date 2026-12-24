"""A branch's tests and push gate judged on cloud machines before tools/ship.sh, which then runs only what they cannot vouch for.

On the Mac, in the branch's checkout, with everything committed:

    uv run python -m source.cloudgreen ask [--machines 8]     push the branch and ask for its verdict: the tests it reaches (source/affected.py, the
                                                              gate's own selection; timing files stay with `jobdesk timing`) and the page tests
                                                              that nothing has judged yet, and the push gate, cut into shares
                                                              (source/cloudplan.py) on the branch cloud/gate
    uv run python -m source.cloudgreen status                 what is judged, what is red, what is missing, and the time since `ask`
                                                              (exit 0: all green; 1: something is red; 3: not finished;
                                                              4: origin did not answer)

and what tools/ship.sh asks:

    uv run python -m source.cloudgreen left <branch> <test files>     those with no green verdict (source/cloudverdict.py) and those that what
                                                                      changed since the tested commit reaches; of the others the tests that
                                                                      the machine skipped, as <file>::<test>
    uv run python -m source.cloudgreen lint <branch> [--tree]         exit 0 when the push gate ran green on these commits (--tree: and on
                                                                      the very tree of HEAD, so on its derived files and its format)
    uv run python -m source.cloudgreen note <branch> <test files>     keeps, in this repository only, what ship itself ran green

On a cloud machine tools/cloud-runner.sh runs these, on the branch's commit:

    uv run python -m source.cloudgreen work <branch> --again <file>       shares of what `ask` asked, until none is free
    uv run python -m source.cloudgreen run <branch> [--shard i/k|lint]    one of k equal shares of all it reaches, or the push gate, unasked
    uv run python -m source.cloudgreen broken <branch> <log>              the machine could not get ready: `status` shows the log's end"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

from . import pages
from .affected import DEPTH, git, select
from .closure import ROOT
from .cloudplan import CORES, LINT, LINT_S, Part, deal, learn, parts, predict, shares
from .cloudverdict import (
    FETCHED,
    SHARE,
    commit_files,
    fetched,
    is_red,
    left,
    lint_verdict,
    note,
    push,
    push_own,
    read,
    records,
    ref,
    remove,
    verdict,
)
from .cloudwork import GATE, Share, at_gate, machine, names, origin, run, work

TIMING = re.compile(r"^pytestmark = pytest\.mark\.timing", re.M)  # tools/ship.sh sends these files to `jobdesk timing`
ASKED = 8  # commits the gate's branch lists at most, newest first
GIVE_UP_S = 7200  # tools/cloud-runner.sh: what is still open so long after it was asked, no machine starts on any more
SECONDS = "seconds.json"  # on the gate's branch: the table of source/cloudplan.py


def base() -> str:
    return git("merge-base", "HEAD", "origin/main").strip()


def reached() -> list[str]:
    """What tools/ship.sh runs before the merge: the pytest files the branch reaches, and every page test."""
    files = [f for f in select(f"{base()}..HEAD", depth=DEPTH) if not TIMING.search((ROOT / f).read_text())]
    return files + pages.every()


def clean() -> str:
    """HEAD, with nothing uncommitted beside it."""
    if git("status", "--porcelain").strip():
        sys.exit("cloudgreen: uncommitted changes: a verdict is about a commit. Commit them, then run again")
    return git("rev-parse", "HEAD").strip()


def gate() -> dict[str, str]:
    """The files of the gate's branch as last fetched; none before the first `ask`."""
    names = git("ls-tree", "-r", "--name-only", FETCHED + GATE).splitlines() if tip(GATE) else []
    return {name: at_gate(name) for name in names}


def tip(branch: str) -> str:
    """The commit of origin's branch as last fetched; "" when there is none."""
    return git("for-each-ref", "--format=%(objectname)", FETCHED + branch).strip()


def seconds(files: dict[str, str]) -> dict[str, dict]:
    """What each test file took the last time: the gate's table, and every verdict fetched since."""
    seen = json.loads(files.get(SECONDS, "{}"))
    for by in records([found for name, *_ in fetched() if (found := read(name))]).values():
        for file, runs in by.items():
            learn(seen, file, runs)
    return seen


def lint_part(seen: dict[str, dict]) -> Part:
    known = seen.get(LINT, {})
    return Part(LINT, known.get("s", LINT_S), known.get("peak", 4000))


def one_shot(branch: str, shard: str, jobs: int) -> int:
    commit = clean()
    # the gate's table alone, without the verdicts fetched here: the machines of the other shares must cut the same way
    seen = json.loads(gate().get(SECONDS, "{}"))
    if shard == LINT:
        return run(branch, commit, Share(LINT, [lint_part(seen)]), base(), jobs)
    i, k = (int(x) for x in shard.split("/"))
    if not 1 <= i <= k:
        sys.exit(f"cloudgreen: --shard {shard}: i/k with 1 <= i <= k, or {LINT}")
    files = reached()
    todo = parts(files, seen, k)
    mine = deal(todo, [sum(p.s for p in todo) / k] * k)[i - 1]
    s = predict([mine], 1)
    print(
        f"cloudgreen: {len(mine)} of the {len(todo)} parts of the {len(files)} files {branch} reaches, {jobs} at a time: {s:.0f} s",
        flush=True,
    )
    return run(branch, commit, Share(f"{i}of{k}", mine), base(), jobs)


class Asked:
    """What the gate's branch asks of `branch`, and what has come back."""

    def __init__(self, branch: str, files: dict[str, str]):
        lines = [line.split() for line in files.get("list", "").splitlines()]
        self.commit = next((commit for b, commit, _ in lines if b == branch), "")
        self.plan = json.loads(files[f"plans/{self.commit}.json"]) if self.commit else {"asked": 0, "shares": []}
        self.shares = names(self.plan)
        mine = [(name, share) for name, b, c, share in fetched() if (b, c) == (branch, self.commit[:9])]
        self.got = {share: found[1] for name, share in mine if share in self.shares and (found := read(name))}
        self.broken = [found[1] for name, share in mine if share.startswith("broken") and (found := read(name))]
        self.open = [share for share in self.shares if "parts" not in self.got.get(share, {})]

    def goes_on(self, commit: str) -> bool:
        """Whether `commit` was asked and machines still take what is open of it."""
        return self.commit == commit and bool(self.open) and time.time() < self.plan["asked"] + GIVE_UP_S


def planned(branch: str, seen: dict[str, dict], machines: int) -> list[list[Part]]:
    """The shares of what nothing has judged yet at HEAD; none when all of it is green."""
    dealt = shares(parts(left(branch, reached(), cloud=True), seen, machines), machines)
    found = lint_verdict(branch)
    if found is None or is_red(found[1]):
        dealt = dealt or [[]]
        dealt[min(machines, len(dealt)) - 1].insert(0, lint_part(seen))  # at the start, not beside the longest part
    return dealt


def with_plan(files: dict[str, str], plan: dict, commit: str) -> dict[str, str]:
    """The files of the gate's branch with `plan` first on its list, in place of what the list had for the same branch."""
    others = [line for line in files.get("list", "").splitlines() if line.split()[0] != plan["branch"]][: ASKED - 1]
    kept = {f"plans/{line.split()[1]}.json" for line in others}
    body = {name: text for name, text in files.items() if name in kept} | {f"plans/{commit}.json": json.dumps(plan)}
    return body | {"list": "\n".join([f"{plan['branch']} {commit} {plan['asked']}", *others]) + "\n"}


def forget_gone_branches() -> None:
    """Removes the verdicts at origin whose branch is not there any more."""
    heads = {
        line.split()[1].removeprefix("refs/heads/") for line in origin("ls-remote", "--heads", "origin").splitlines()
    }
    if gone := [name for name in heads if (m := SHARE.fullmatch(name)) and m[1] not in heads]:
        remove(gone)


def ask(branch: str, machines: int) -> int:
    commit = clean()
    if branch in ("main", "HEAD"):
        sys.exit("cloudgreen: ask judges a branch before it is shipped: git switch <branch>")
    origin("fetch", "-q", "origin")
    if not git("rev-list", "origin/main..HEAD").strip():
        sys.exit(f"cloudgreen: {branch} has no commit that origin/main lacks: nothing to judge")
    if not push_own(commit, branch):
        sys.exit(
            f"cloudgreen: {branch} could not be pushed: origin has commits of it that this branch never had (git log HEAD..origin/{branch}; "
            f"git pull --rebase origin {branch} takes them in), or takes no push"
        )
    for _ in range(5):  # someone else may ask at the same time
        origin("fetch", "-q", "origin")
        files, was = gate(), tip(GATE)
        now = Asked(branch, files)
        if now.goes_on(commit):
            print(f"cloudgreen: {branch} {commit[:9]} was asked before, {len(now.open)} shares are open: see status")
            return 0
        seen = seconds(files)
        dealt = planned(branch, seen, machines)
        if not dealt:
            print(f"cloudgreen: everything {branch} reaches is green already: sh tools/ship.sh")
            return 0
        plan = {"branch": branch, "base": base(), "asked": int(time.time()), "machines": machines}
        plan["shares"] = [[p.json() for p in share] for share in dealt]
        body = with_plan(files, plan, commit) | {SECONDS: json.dumps(seen, indent=0, sort_keys=True)}
        if push(commit_files(body, f"judge {branch} {commit[:9]}"), GATE, instead_of=was):
            break
    else:
        sys.exit(
            f"cloudgreen: {GATE} could not be pushed: ask again, and if it stays so, look at what origin says to a push"
        )
    forget_gone_branches()
    todo = [p for share in dealt for p in share]
    n, s = len({p.file for p in todo} - {LINT}), predict(dealt, machines)
    print(
        f"cloudgreen: asked for {n} test files of {branch} {commit[:9]}: {len(todo)} parts in {len(dealt)} shares, {s:.0f} s on {machines} machines"
    )
    return 0


def part_line(p: Part) -> str:
    return p.file + (f" ({len(p.only)} of its tests)" if p.only else " (the rest of its tests)" if p.but else "")


def missing_line(share: str, todo: list[Part], got: dict) -> str:
    by = f"{got['claim']['by']} has it" if "claim" in got else "no machine has it"
    what = ", ".join(part_line(p) for p in todo[:4]) + (", ..." if len(todo) > 4 else "")
    return f"--- missing: share {share.partition('-')[2]}, {by}: {what}"


def ran_lines(ran: list[dict]) -> list[str]:
    """What to know of the parts that ran: the red ones with their last lines, those red once, and what ship still runs."""
    out = [f"--- RED {r['file']} rc={r['rc']} ({r['s']} s)\n{r['tail']}" for r in ran if is_red(r)]
    out += [f"--- red once, green when it ran again alone: {r['file']}" for r in ran if "red_once" in r]
    here = sorted({r["file"] for r in ran if r["rc"] == 5 or (r["rc"] == 0 and r.get("skipped"))})
    return out + ([f"--- not all of it ran there, so ship runs the rest here: {' '.join(here)}"] if here else [])


def summary(branch: str, now: Asked, ran: list[dict]) -> str:
    red = sorted({r["file"] for r in ran if is_red(r)})
    lint = next(("red" if is_red(r) else "green" for r in ran if r["file"] == LINT), "not judged by this ask")
    ends = [v["ended"] for v in now.got.values() if "ended" in v]
    took = f"{'last' if ends else 'no'} verdict {max(ends, default=int(time.time())) - now.plan['asked']} s after ask"
    done = f"{len(now.shares) - len(now.open)} of {len(now.shares)} shares judged"
    return f"cloudgreen: {branch} {now.commit[:9]}: {done}, red {red}, lint {lint}, {took}"


def status(branch: str) -> int:
    origin("fetch", "-q", "origin")
    now = Asked(branch, gate())
    if not now.commit:
        sys.exit(f"cloudgreen: nothing was asked for {branch}: uv run python -m source.cloudgreen ask")
    ran = [r for v in now.got.values() for r in v.get("parts", ())]
    lines = [f"--- a machine could not get ready ({v['by']}):\n{v['broken']}" for v in now.broken] + ran_lines(ran)
    lines += [
        missing_line(share, [Part.of(p) for p in now.shares[share]], now.got.get(share, {})) for share in now.open
    ]
    print("\n".join([*lines, summary(branch, now, ran)]))
    return 1 if any(is_red(r) for r in ran) else 3 if now.open else 0


def broken(branch: str, log: Path) -> int:
    commit = git("rev-parse", "HEAD").strip()
    said = verdict(commit, f"broken: {branch}", broken=log.read_text(errors="replace")[-3000:], by=machine())
    return 0 if push(said, ref(branch, commit, "broken" + re.sub(r"\W", "", machine()))) else 1


def lint(branch: str, tree: bool) -> int:
    found, on = lint_verdict(branch), "on these commits"
    if found and tree:
        same = not git("diff", "--name-only", found[0], "HEAD")
        found, on = found if same else None, "on this very tree"
    state = "has not run" if found is None else "is red" if is_red(found[1]) else "ran green"
    print(f"cloudgreen: the push gate {state} {on} in the cloud", file=sys.stderr)
    return 0 if state == "ran green" else 1


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="python -m source.cloudgreen", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="verb", required=True)
    verbs = {v: sub.add_parser(v) for v in ("ask", "status", "left", "lint", "note", "work", "run", "broken")}
    for v in ("ask", "status"):
        verbs[v].add_argument("branch", nargs="?", default=git("rev-parse", "--abbrev-ref", "HEAD").strip())
    verbs["ask"].add_argument("--machines", type=int, default=8)
    for v in ("left", "lint", "note", "work", "run", "broken"):
        verbs[v].add_argument("branch")
    for v in ("left", "note"):
        verbs[v].add_argument("tests", nargs="*")
    for v in ("work", "run"):
        verbs[v].add_argument("-j", type=int, default=CORES)
    verbs["lint"].add_argument("--tree", action="store_true")
    verbs["work"].add_argument("--again", type=Path, required=True)
    verbs["run"].add_argument("--shard", default="1/1")
    verbs["broken"].add_argument("log", type=Path)
    a = p.parse_args(argv)
    if a.verb == "left":
        rest = left(a.branch, a.tests)
        some = {of for r in rest if (of := r.partition("::")[0]) != r}
        done = f"{len(a.tests) - len(set(rest) & set(a.tests))} of {len(a.tests)} files are green already"
        print(
            f"cloudgreen: {done}{f', {len(some)} of them but for tests that were skipped there' if some else ''}",
            file=sys.stderr,
        )
        print("\n".join(rest))
        return 0
    if a.verb == "note":
        note(a.branch, a.tests)
        return 0
    return {
        "ask": lambda: ask(a.branch, a.machines),
        "status": lambda: status(a.branch),
        "lint": lambda: lint(a.branch, a.tree),
        "work": lambda: work(a.branch, clean(), a.j, a.again),
        "run": lambda: one_shot(a.branch, a.shard, a.j),
        "broken": lambda: broken(a.branch, a.log),
    }[a.verb]()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
