"""How the tests a branch reaches are cut into parts and dealt into shares, from what each test took the last time (source/cloudgreen.py runs them).

A part is one process: a test file, or some tests of a file that takes long. A share is what a machine takes at once: a list of parts for its
cores. The shares get smaller towards the end of the list (guided self-scheduling), because the measured seconds are off by a third either way
from one cloud machine to the next (12-25: 15 shares of the same files on two commits took 0.65 to 1.43 of what the first run said): the machine
that turns out fast takes one more small share, and no machine holds a large one when the others are done.

The seconds are a table {file: {"s", "peak", "start", "shared", "tests"}}, learned from the verdicts (learn): the whole file's seconds, the peak
memory (MB) of one process, and for a file worth dividing what its process costs before the first test, the setup of each shared fixture, and
each test's own seconds with the shared fixtures it takes (tests/part.py)."""

from __future__ import annotations

import hashlib
import heapq
import math
from collections.abc import Iterable
from dataclasses import dataclass

LINT = "lint"  # the part that is the push gate, not a test file
CORES = 4  # of a cloud machine
PIECE = 60.0  # s: a file that takes less is never divided
PER_CORE = 4  # a part is at most a quarter of what each core has to do, so the end of the run stays even
WORTH = 3.0  # a part is at least this many times what every part of the file pays again (its start and shared fixtures)
SHARE = 240.0  # s of one core: the smallest share, a minute of a machine; each costs origin two pushes
UNTIMED = 15.0  # s: a file no verdict has timed (the median of 765 files is 8 s, the mean 24 s)
PAGE_S = 1.0  # s: a page test file no verdict has timed (173 took 147 s of one core)
LINT_S = 300.0  # the push gate, until a verdict has timed it
START_S = 5.0  # what a test process costs before its first test, until a green run has timed it
PEAK = 1500  # MB: a part no verdict has measured


@dataclass(frozen=True)
class Part:
    """`file` whole, or the tests `only` names, or all of it `but` those the file's other parts name."""

    file: str
    s: float
    peak: int = PEAK
    only: tuple[str, ...] | None = None
    but: tuple[str, ...] = ()

    def tests(self) -> dict[str, list[str]]:
        """What tests/part.py is told to run."""
        return {"only": list(self.only)} if self.only is not None else {"but": list(self.but)} if self.but else {}

    def json(self) -> dict:
        return {"file": self.file, "s": self.s, "peak": self.peak, **self.tests()}

    @staticmethod
    def of(d: dict) -> Part:
        only = d.get("only")
        return Part(d["file"], d["s"], d["peak"], tuple(only) if only else None, tuple(d.get("but", ())))


def digest(ids: Iterable[str]) -> str:
    """One word for a set of node ids."""
    return hashlib.sha256("\n".join(sorted(set(ids))).encode()).hexdigest()[:16]


def ran(records: list[dict]) -> tuple[set[str], set[str]] | None:
    """(the tests that passed, those that were only skipped) in `records`, the runs of one file on one commit; None unless each run saw the
    same tests in the file, and these are all of them. (A run that broke off has no "all".)"""
    passed = {i for r in records for i in r.get("tests", ())}
    skipped = {i for r in records for i in r.get("skipped", ())} - passed
    whole = passed | skipped
    return (passed, skipped) if whole and {r.get("all") for r in records} == {digest(whole)} else None


def all_passed(records: list[dict]) -> bool:
    return (of := ran(records)) is not None and not of[1]


def expected(file: str, seen: dict) -> dict:
    """What the table says of `file` (`seen`), with a guess for what it does not say; of a page test file never its tests, because node runs
    it whole."""
    if file.endswith(".mjs"):
        return {"s": PAGE_S, "peak": PEAK} | seen | {"tests": {}}
    return {"s": UNTIMED, "peak": PEAK} | seen


def cut(file: str, seen: dict, piece: float) -> list[Part]:
    """`file` as one part, or as parts of about `piece` seconds when its tests were timed and dividing it is worth what every part pays again."""
    seen = expected(file, seen)
    s, peak = seen["s"], seen["peak"]
    tests, shared = seen.get("tests", {}), seen.get("shared", {})
    again = seen.get("start", 0.0) + sum(shared.values())
    size = max(piece, WORTH * again)
    n = min(math.ceil((s - again) / (size - again)), len(tests)) if s > size else 1
    if n < 2:
        return [Part(file, s, peak)]
    load, has, mine = [seen["start"]] * n, [set() for _ in range(n)], [[] for _ in range(n)]

    def with_(i: int, own: float, needs: list[str]) -> float:
        return load[i] + own + sum(shared.get(k, 0.0) for k in needs if k not in has[i])

    for test, (own, *needs) in sorted(tests.items(), key=lambda t: (-t[1][0], t[0])):
        room = [i for i in range(n) if with_(i, own, needs) <= size]
        # where it adds least, so that the tests of one fixture stay together, while there is room; else where it ends first
        i = min(room or range(n), key=lambda i: (with_(i, own, needs) - (load[i] if room else 0.0), load[i], i))
        load[i] = with_(i, own, needs)
        has[i].update(needs)
        mine[i].append(test)
    least = min(range(n), key=lambda i: (load[i], i))  # it also takes the tests nobody has timed
    named = tuple(sorted(t for i in range(n) if i != least for t in mine[i]))
    return [
        Part(file, round(load[i], 1), peak, but=named)
        if i == least
        else Part(file, round(load[i], 1), peak, tuple(sorted(mine[i])))
        for i in range(n)
    ]


def parts(files: Iterable[str], seen: dict[str, dict], machines: int) -> list[Part]:
    """`files` cut for `machines` machines, longest part first."""
    files = sorted(files)
    each = sum(expected(f, seen.get(f, {}))["s"] for f in files) / (machines * CORES)
    cut_ = [p for f in files for p in cut(f, seen.get(f, {}), max(PIECE, each / PER_CORE))]
    return sorted(cut_, key=lambda p: (-p.s, p.file, p.only or ()))


def deal(todo: list[Part], sizes: list[float]) -> list[list[Part]]:
    """`todo` (longest first) into shares of about `sizes` seconds: each part goes where most room is left."""
    room = [(-size, i) for i, size in enumerate(sizes)]
    heapq.heapify(room)
    out: list[list[Part]] = [[] for _ in sizes]
    for p in todo:
        left, i = heapq.heappop(room)
        out[i].append(p)
        heapq.heappush(room, (left + p.s, i))
    return out


def shares(todo: list[Part], machines: int) -> list[list[Part]]:
    """`todo` as the list `machines` machines take from: each next share is a half machine's part of what is then left."""
    left, sizes = sum(p.s for p in todo), []
    while left > 0:
        size = max(SHARE, left / (2 * machines))
        sizes.append(left if left < 1.5 * size else size)
        left -= sizes[-1]
    return [share for share in deal(todo, sizes) if share]


def predict(dealt: list[list[Part]], machines: int) -> float:
    """Seconds until the last machine is done, when each takes the next share as soon as a core has nothing to start."""
    todo, own = iter(dealt), [[] for _ in range(machines)]
    cores = [(0.0, m) for _ in range(CORES) for m in range(machines)]
    end = 0.0
    while cores:
        t, m = heapq.heappop(cores)
        if not own[m]:
            own[m] = list(next(todo, ()))
        if own[m]:
            end = max(end, t + own[m][0].s)
            heapq.heappush(cores, (t + own[m].pop(0).s, m))
    return end


def total(took: dict) -> float:
    """The seconds of the tests in a record or a table entry, with the shared fixtures they needed."""
    return sum(t[0] for t in took.get("tests", {}).values()) + sum(took.get("shared", {}).values())


def merged(took: list[dict]) -> dict[str, dict]:
    """What the records and table entries `took`, oldest first, say of the tests and the shared fixtures."""
    return {k: {name: s for t in took for name, s in t.get(k, {}).items()} for k in ("tests", "shared")}


def process_start(ended: list[dict]) -> float:
    """What a process cost before its first test, on average over whole runs or parts that ended green."""
    before = [max(r["s"] - total(r), 0.0) for r in ended]
    return round(sum(before) / len(before), 1) if before else START_S


def learn(seen: dict[str, dict], file: str, records: list[dict]) -> None:
    """Takes the seconds of one file's runs on one commit into `seen`. A red run tells what its green tests took, not what the file takes."""
    ended = [r for r in records if r["rc"] == 0]
    if not ended and not any(r.get("tests") for r in records):
        return
    peak = max(r["peak"] for r in records)
    whole = next((r for r in reversed(ended) if not r.get("part")), None)
    if whole and whole["s"] <= PIECE:
        seen[file] = {"s": whole["s"], "peak": peak}
        return
    # what was known of the tests goes when all of them passed again
    before = {} if whole or all_passed(ended) else seen.get(file, {})
    now = merged([before, *records])
    start = process_start(ended) if ended else before.get("start", START_S)
    seen[file] = {"s": whole["s"] if whole else round(start + total(now), 1), "peak": peak, "start": start, **now}
