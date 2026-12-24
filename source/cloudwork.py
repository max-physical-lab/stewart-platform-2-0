"""A cloud machine at work on a branch: runs parts of its tests and its push gate, a few at a time, and pushes a verdict per share
(source/cloudgreen.py `run` and `work`; source/cloudplan.py: parts and shares; source/cloudverdict.py: verdicts)."""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

import psutil

from .affected import git
from .closure import ROOT
from .cloudplan import CORES, LINT, Part, digest
from .cloudverdict import FETCHED, FILE, is_red, push, ref, verdict

GATE = "cloud/gate"
WAITS = (0, 2, 8, 30)  # s before each try of something origin has to answer
AWAY = 4  # the exit code when origin never did: not 1, which says that something is red
LOOK_S = 60.0  # s between two looks at the gate's branch
GRACE_S, SLOW = (
    120.0,
    1.5,
)  # a share is overdue after this much more than, and this many times, what it took the last time
MEMORY = 0.85  # of the machine's: what the parts that run at once may take together, by what each took the last time
TAIL = 3000  # characters of a red part's output


def tree(pid: int) -> list[psutil.Process]:
    try:
        top = psutil.Process(pid)
        return [top, *top.children(recursive=True)]
    except psutil.NoSuchProcess:
        return []


def oom_kills() -> int:
    """How many processes this machine's kernel has killed for want of memory. (macOS has no such count, and runs no share.)"""
    vmstat = Path("/proc/vmstat")
    lines = vmstat.read_text().splitlines() if vmstat.exists() else []
    return sum(int(line.split()[1]) for line in lines if line.startswith("oom_kill "))


class Running:
    """One part in its own process group."""

    def __init__(self, part: Part, base: str):
        self.part, self.peak, self.dir = part, 0, tempfile.TemporaryDirectory(prefix="cloudgreen-")
        self.spec, self.out, self.log = (Path(self.dir.name) / name for name in ("part.json", "part.json.out", "log"))
        self.spec.write_text(json.dumps(part.tests()))
        env = {"SP2_NO_JOBDESK": "cloud session: no jobdesk", **os.environ}
        if part.file == LINT:
            command, env = (
                ["sh", "tools/lint.sh"],
                env | {"BASE": base, "SP2_LINT_KEEP_GOING": "1", "SP2_LINT_AT_ONCE": "1"},
            )
        elif part.file.endswith(".mjs"):
            says = ["--test-reporter=./tests/part.mjs", f"--test-reporter-destination={self.out}"]
            shows = ["--test-reporter=spec", "--test-reporter-destination=stdout"]
            command = ["sh", "tools/test-one.sh", part.file, *shows, *says]
        else:
            command = ["sh", "tools/test-one.sh", part.file, "-p", "tests.part", "--part", str(self.spec)]
        self.ooms, self.t0 = oom_kills(), time.monotonic()
        with self.log.open("wb") as log:
            self.proc = subprocess.Popen(
                command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True
            )

    def measure(self) -> None:
        now = 0
        for p in tree(self.proc.pid):
            with suppress(psutil.Error):
                now += p.memory_info().rss
        self.peak = max(self.peak, now >> 20)

    def end(self) -> None:
        """Stops it and everything it started."""
        for p in tree(self.proc.pid):
            with suppress(psutil.Error):
                p.kill()
        self.proc.wait()
        self.dir.cleanup()

    def record(self) -> dict:
        """What came of it, once the process is over."""
        rc, said = self.proc.returncode, self.out.read_text() if self.out.exists() else ""
        tail = self.log.read_text(errors="replace")[-TAIL:]
        if oom_kills() > self.ooms:
            rc, tail = rc or 137, f"{tail}\ncloudgreen: the kernel killed a process for want of memory while this ran"
        r = {"file": self.part.file, "rc": rc, "s": round(time.monotonic() - self.t0, 1), "peak": self.peak}
        r |= {"part": True} if self.part.tests() else {}
        r |= json.loads(said or "{}")  # (node makes the file when it starts, and fills it at the end)
        if "tests" in r and "all" not in r:  # tests/part.mjs tells of all tests of a file: node runs no part of one
            r["all"] = digest([*r["tests"], *r["skipped"], *r["red"]])
        self.dir.cleanup()
        return r | ({"tail": tail} if is_red(r) else {})


@dataclass
class Share:
    name: str
    parts: list[Part]
    records: list[dict] = field(default_factory=list)


class Bench:
    """Runs share after share, `jobs` parts at a time while the memory they took the last time fits. A red part runs once more, alone, after
    everything else, as in the gate; one that passes then keeps its first output as "red_once"."""

    def __init__(self, jobs: int, base: str, take: Callable[[], Share | None], give: Callable[[Share], None]):
        self.jobs, self.base, self.take, self.give = jobs, base, take, give
        self.running: list[tuple[Running, Share, dict | None]] = []  # (.., the first record of a part that runs again)
        self.todo: list[tuple[Part, Share]] = []
        self.again: list[tuple[Part, Share, dict]] = []
        self.empty = False  # `take` has nothing more
        self.room = psutil.virtual_memory().total * MEMORY / 2**20

    def start(self, part: Part, share: Share, first: dict | None = None) -> None:
        self.running.append((Running(part, self.base), share, first))

    def fits(self, part: Part) -> bool:
        return part.peak + sum(max(r.peak, r.part.peak) for r, _, _ in self.running) <= self.room

    def fill(self) -> bool:
        """Starts what there is a core and memory for. False: nothing runs and nothing is left."""
        while len(self.running) < self.jobs and (self.todo or not self.empty):
            if not self.todo:
                share = self.take()
                self.empty = share is None
                self.todo = [(p, share) for p in share.parts] if share else []
                continue
            if self.running and not self.fits(self.todo[0][0]):
                break
            self.start(*self.todo.pop(0))
        if not self.running and self.again:
            self.start(*self.again.pop(0))
        return bool(self.running)

    def reap(self) -> None:
        for one in [r for r in self.running if r[0].proc.poll() is not None]:
            self.running.remove(one)
            run, share, first = one
            r = run.record()
            print(
                f"{'RED' if is_red(r) else 'ok '} {r['file']} {r['s']} s {r['peak']} MB{' (again)' if first else ''}",
                flush=True,
            )
            if is_red(r) and first is None:
                self.again.append((run.part, share, r))
                continue
            share.records.append(r | ({"red_once": first["tail"]} if first and not is_red(r) else {}))
            if len(share.records) == len(share.parts):
                self.give(share)

    def work(self, stop: Callable[[], bool] = lambda: False) -> bool:
        """Until nothing is left to take. False: `stop` said to end first, and what ran was ended without a verdict."""
        looked = measured = began = time.monotonic()
        cpu, used = psutil.cpu_times(), psutil.virtual_memory().used
        try:
            while self.fill():
                time.sleep(0.2)
                now = time.monotonic()
                if now - measured > 1:
                    measured = now
                    used = max(used, (m := psutil.virtual_memory()).total - m.available)
                    for r, _, _ in self.running:
                        r.measure()
                for r in (r for r, _, _ in self.running if not r.peak):  # a short one gets one look at least
                    r.measure()
                if now - looked > LOOK_S:
                    looked = now
                    if stop():
                        return False
                self.reap()
            return True
        finally:
            for r, _, _ in self.running:
                r.end()
            idle = (psutil.cpu_times().idle - cpu.idle) / max(time.monotonic() - began, 1) / psutil.cpu_count()
            print(
                f"cloudgreen: the cores were {100 * (1 - idle):.0f} % busy, memory peaked at {used / 2**30:.1f} GB",
                flush=True,
            )


def give(branch: str, commit: str, base: str, share: Share) -> None:
    """Pushes what came of a share, if `commit` is what ran: nobody committed or changed a file of it meanwhile."""
    name = ref(branch, commit, share.name)
    if git("rev-parse", "HEAD").strip() != commit or git("status", "--porcelain", "--untracked-files=no").strip():
        sys.exit(f"cloudgreen: the checkout changed while {name} ran: its share has no verdict")
    red, ended = sorted({r["file"] for r in share.records if is_red(r)}), time.time()
    since = float(os.environ.get("T0", ended))  # when tools/cloud-runner.sh began on this commit
    title = f"green: {branch} {share.name}"
    body = verdict(commit, title, base=base, parts=share.records, by=machine(), ended=int(ended))
    for wait in WAITS:
        time.sleep(wait)
        if push(body, name):
            at = f"last part ended at {ended - since:.0f} s, pushed at {time.time() - since:.0f} s"
            print(f"cloudgreen: {len(share.records)} parts, {len(red)} red {red}: {at}: {name}", flush=True)
            return
    sys.exit(f"cloudgreen: {name} could not be pushed: its share has no verdict")


def machine() -> str:
    return os.environ.get("CLOUD_MACHINE") or f"{sys.platform}-{os.getpid()}"


def at_gate(path: str) -> str:
    return git("show", f"{FETCHED}{GATE}:{path}")


def names(plan: dict) -> dict[str, list[dict]]:
    """share -> its parts, of a plan on the gate's branch."""
    dealt = plan["shares"]
    return {f"{plan['asked']}-{i + 1}of{len(dealt)}": share for i, share in enumerate(dealt)}


def origin(*args: str) -> str:
    """git() for a command that talks to origin: a network that is away for a moment, or another fetch in this repository that holds a ref,
    ends no run. When it stays so, one line says why and the exit code is AWAY."""
    said = ""
    for wait in WAITS:
        time.sleep(wait)
        try:
            return git(*args)
        except subprocess.CalledProcessError as err:
            said = " ".join(err.stderr.split())
    print(f"cloudgreen: `git {' '.join(args)}` failed {len(WAITS)} times: {said}", file=sys.stderr)
    sys.exit(AWAY)


class Taker:
    """Takes the shares of one asked commit, one at a time, by making the share's branch: the server lets one machine make it."""

    def __init__(self, branch: str, commit: str):
        self.branch, self.commit = branch, commit
        self.plan = json.loads(at_gate(f"plans/{commit}.json"))
        self.names = names(self.plan)
        self.gate = git("rev-parse", FETCHED + GATE).strip()
        self.mine: set[str] = set()
        self.held: dict[str, float] = {}  # a share another machine runs -> when it may be taken over

    def seen(self) -> dict[str, str]:
        """share -> the commit its branch has at origin."""
        prefix = f"refs/heads/{ref(self.branch, self.commit, '')}"
        lines = origin("ls-remote", "origin", f"{prefix}{self.plan['asked']}-*").splitlines()
        return {name.removeprefix(prefix): sha for sha, name in (line.split() for line in lines)}

    def late(self, seen: dict[str, str]) -> list[str]:
        """The shares whose machine should have been done by now; `held` gets the others that still have no verdict."""
        self.held = {}
        mine = ref(self.branch, self.commit, "")
        origin(
            "fetch", "-q", "origin", f"+refs/heads/{mine}{self.plan['asked']}-*:{FETCHED}{mine}{self.plan['asked']}-*"
        )
        for n in seen.keys() - self.mine:
            if claim := json.loads(git("show", f"{FETCHED}{mine}{n}:{FILE}")).get("claim"):
                self.held[n] = claim["until"]
        return [n for n, until in self.held.items() if until < time.time()]

    def take(self) -> Share | None:
        for turn in range(3 * len(self.names)):
            seen = self.seen()
            free = [n for n in self.names if n not in seen][: self.plan["machines"]] or self.late(seen)
            if not free:
                return None
            name = (
                random.choice(free) if turn else free[0]
            )  # the longest part first; machines that reach for it together spread out
            parts = [Part.of(p) for p in self.names[name]]
            until = time.time() + GRACE_S + SLOW * (sum(p.s for p in parts) / CORES + max(p.s for p in parts))
            claim = verdict(self.commit, f"claim: {self.branch} {name}", claim={"by": machine(), "until": int(until)})
            if push(claim, ref(self.branch, self.commit, name), instead_of=seen.get(name, "")):
                self.mine.add(name)
                print(f"cloudgreen: took {name}, {len(parts)} parts", flush=True)
                return Share(name, parts)
            time.sleep(random.uniform(0, 2))
        sys.exit(
            f"cloudgreen: no share of {self.branch} could be taken, and origin says some are free: it takes no push from here"
        )

    def outdated(self) -> bool:
        """Whether the gate now asks something else of this branch."""
        now = origin("ls-remote", "origin", f"refs/heads/{GATE}").split()
        if not now or now[0] == self.gate:
            return False
        origin("fetch", "-q", "origin", f"+refs/heads/{GATE}:{FETCHED}{GATE}")
        self.gate = now[0]
        mine = [self.commit, str(self.plan["asked"])]
        return any(b == self.branch and rest != mine for b, *rest in map(str.split, at_gate("list").splitlines()))


def work(branch: str, commit: str, jobs: int, again: Path) -> int:
    """Runs shares of the plan the gate holds for `commit`, the one checked out, until none is free. `again` gets the time at which a share
    that another machine still runs may be taken over; it is left empty when every share has its verdict, or nothing is asked."""
    origin("fetch", "-q", "origin", f"+refs/heads/{GATE}:{FETCHED}{GATE}")
    if [branch, commit] not in [line.split()[:2] for line in at_gate("list").splitlines()]:
        print(f"cloudgreen: nothing is asked for {branch} {commit[:9]}", flush=True)
        again.write_text("")
        return 0
    taker = Taker(branch, commit)
    base = taker.plan["base"]
    done = Bench(jobs, base, taker.take, lambda s: give(branch, commit, base, s)).work(taker.outdated)
    if done:
        taker.late(taker.seen())
    else:
        print(f"cloudgreen: {branch} moved on: what ran on {commit[:9]} was ended", flush=True)
    again.write_text(str(int(min(taker.held.values()) + 1)) if done and taker.held else "")
    return 0


def run(branch: str, commit: str, share: Share, base: str, jobs: int) -> int:
    """Runs one share on `commit`, the one checked out, and pushes its verdict: 1 when a part of it is red."""
    todo = [share]
    if share.parts:
        Bench(jobs, base, lambda: todo.pop() if todo else None, lambda s: give(branch, commit, base, s)).work()
    return int(any(is_red(r) for r in share.records))
