"""A `cloud-batch.sh run` driven in lock-step, so no test depends on how fast the machine is.

The scheduler's only clock is a file the test writes (SP2_BATCH_CLOCK) and it advances one tick at a time on the test's word
(SP2_BATCH_TICKS: after tick N it writes done.N and waits for go.N). The stub jobs end when the test says so (a finish.<name>
file holding the exit code), and the test waits for events (the job's own end line and its process being gone), never for a
number of seconds. The tests' only waits are "until this happened", with a generous cap that only a hang can hit.

Stub job commands (the command string of `add`): `stall` (prints a line, then waits to be killed), `fail` / `fail69` (exit 7 /
69 at once), `gone:` (exit 66 with a SET-GONE line: the queued products are gone from S3), anything else waits for finish.<name> (name = the part
after a `prefix:`). Prefixes, which act before the job
reports it started: `down:` the box goes away (the stub cloud-up --check fails until a plain `up`), `downstay:` and a plain
`up` cannot bring it back until the test removes the `stay` file, `once69:` the first run takes the box down and exits 69."""

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BATCH = ROOT / "tools" / "cloud-batch.sh"
T0 = 1_000_000

# The stub commands (tests/stubs/*.sh) the scheduler is pointed at, copied into each test's tmp dir:
# run.sh (the job runner), up.sh (cloud-up), size.sh (the size picker: prints $STUB_SIZE_TYPE, nothing and exit 1 when unset,
# as when AWS would not say the quota), cpu.sh (the box's CPU counters, tools/cloud-cpu.sh: "<busy jiffies> <total jiffies>"
# accumulated on the scheduler's fake clock at the cores the test sets, 100 jiffies a core-second; $STUB_STATE/cpu.off: no reading).
STUBS = Path(__file__).resolve().parent / "stubs"


class Batch:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        for name in ("cpu", "run", "up", "size"):
            shutil.copyfile(STUBS / f"{name}.sh", tmp / f"{name}.sh")
        (tmp / "state").mkdir()
        (tmp / "state" / "vcpu").write_text("8\n")  # 8 vCPU -> 10 slots (no mem file: the RAM is unknown, memory is not limited)
        self.state = tmp / "box"
        self.state.mkdir()
        self.events = tmp / "events"
        self.queue = tmp / "q.tsv"  # (the old tools' file: the journal q.journal replaces it)
        self.journal = tmp / "q.journal"
        self.env = {
            **os.environ, "SP2_BATCH_QUEUE": str(self.queue), "SP2_BATCH_RUN": str(tmp / "run.sh"), "SP2_BATCH_UP": str(tmp / "up.sh"), "SP2_BATCH_SIZE": str(tmp / "size.sh"),
            "SP2_BATCH_SAR": 'echo "sar stub" > "$1"', "SP2_CLOUD_STATE": str(tmp / "state"), "STUB_EVENTS": str(self.events),
            "STUB_STATE": str(self.state), "SP2_BATCH_OUT": str(tmp / "out"), "SP2_BATCH_SNAPSHOT": "0",
            "SP2_MEM_SEED": str(tmp / "mem-seed.tsv"), "SP2_MEM_LEARNED": str(tmp / "mem-learned.tsv"),  # (the estimate of a job: nothing but the test's own files)
            "SP2_CPU_LEARNED": str(tmp / "cpu-learned.tsv"),
            "SP2_BATCH_HARD_PCT": "125",  # (the hard cap on processes = the nominal slots, 1.25 x vCPU: the slot tests below count n; the work-conserving rules set it to 300)
            "SP2_BATCH_CPU": "true", "SP2_BATCH_CPU_GRACE_S": "60",  # (no CPU reading unless a test turns the stand-in on, Batch.cpu(): the slot rule alone)
            "SP2_BATCH_UP_GRACE_S": "60",  # (tests wait for the stub cloud-up to finish within a tick: ticks are the test's, not a timer's)
        }

    def cpu(self, cores):
        """The box's CPU stand-in on (call before Run), burning this many cores from now on; the scheduler sees it only through its readings."""
        self.env["SP2_BATCH_CPU"] = f"bash {self.tmp / 'cpu.sh'}"
        (self.state / "cpu.cores").write_text(f"{cores}\n")

    def load(self, v):
        """The box's loadavg from the next reading on (default: the cores the stand-in burns)."""
        (self.state / "cpu.load").write_text(f"{v}\n")

    def jcpu(self, *units):
        """The CPU the box's job units show from the next reading on: (pid, cpu-seconds used so far) pairs; the unit id ends in the cloud-run's pid, as on the box."""
        (self.state / "jcpu.lines").write_text("".join(f"J lane-work-abc1234-{pid} {int(s * 1_000_000)}\n" for pid, s in units))

    def mem_avail(self, gb):
        """The box's MemAvailable from the next reading on (needs the CPU stand-in on: cpu())."""
        (self.state / "mem.avail").write_text(f"{gb}\n")

    def sh(self, *args, **kw):
        env = {**self.env, **kw.pop("env", {})}
        return subprocess.run(["bash", str(BATCH), *args], env=env, capture_output=True, text=True, cwd=ROOT, timeout=120, **kw)

    def add(self, owner, n, est, cmd, paths="out", *opts, ref="HEAD"):
        r = self.sh("add", *opts, owner, ref, str(n), str(est), paths, cmd)
        assert r.returncode == 0, r.stderr
        return r.stdout

    def lines(self):
        return self.events.read_text().splitlines() if self.events.exists() else []

    def ev(self, kind):  # [kind, n, cmd] of one kind of stub event
        return [ln.split(maxsplit=2) for ln in self.lines() if ln.startswith(kind + " ")]

    def ups(self):
        """The cloud-up calls that start, stop or hold the box (not the liveness checks or the lease renewals); the batch's own --down
        carries its lease name."""
        skip = (" --check", " --lease", " --release")
        return [ln.replace(" --batch-finish " + ln.split()[-1], "") if "--batch-finish" in ln else ln
                for ln in self.lines() if ln.startswith("up") and not any(s in ln for s in skip)]

    def run_dir(self):
        return max((self.tmp / "out").glob("batch-*/"), key=lambda p: p.name)

    def summary(self):
        return max((self.tmp / "out").glob("batch-*.md"), key=lambda p: p.name)

    def starts(self):  # the scheduler's own record, in start order: [id, n, cmd, busy-after]
        if not (self.tmp / "out").exists() or not list((self.tmp / "out").glob("batch-*/")):
            return []
        f = self.run_dir() / "starts"
        return [ln.split() for ln in f.read_text().splitlines()] if f.exists() else []

    def events_of(self, op):  # the journal's events of one kind, as field lists (ts, op, …)
        if not self.journal.exists():
            return []
        return [ln.split("\t") for ln in self.journal.read_text().splitlines() if ln.split("\t")[1:2] == [op]]

    def done(self):
        """The finished jobs as the old done file had them: id owner sha n est paths cmd dir exit wall status."""
        adds = {e[2]: e[2:] for e in self.events_of("add")}
        return [[*adds[e[2]][:8], *e[3:6]] for e in self.events_of("done")]

    def exit_codes(self):
        return {d[0]: d[8] for d in self.done()}


LIVE: list[subprocess.Popen] = []  # every scheduler this process started (tests/conftest.py reaps what a test left running)


def reap() -> list[int]:
    """Kill the process group (the scheduler, its stub jobs and cloud-up) of every scheduler still alive; the pids that were."""
    left = []
    for p in LIVE:
        if p.poll() is None:
            left.append(p.pid)
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
    LIVE.clear()
    return left


def _dead(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


class Run:
    def __init__(self, b, *args, env=None):
        self.b = b
        self.dir = b.tmp / "ticks"
        self.dir.mkdir()
        self.clock = b.tmp / "clock"
        self.t = T0
        self._clock()
        env = {**b.env, "SP2_BATCH_TICKS": str(self.dir), "SP2_BATCH_CLOCK": str(self.clock), "SP2_BATCH_WATCH_PID": str(os.getpid()), **(env or {})}
        self.p = subprocess.Popen(["bash", str(BATCH), "run", *args], env=env, cwd=ROOT, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, start_new_session=True)  # (own group: reap() kills the tree)
        LIVE.append(self.p)
        self.n = 0

    def _clock(self):
        tmp = self.clock.with_name("clock.new")
        tmp.write_text(f"{self.t}\n")
        os.replace(tmp, self.clock)

    def until(self, pred, what, timeout=60):
        end = time.monotonic() + timeout
        while not pred():
            assert time.monotonic() < end, f"hung waiting for {what}"
            time.sleep(0.005)

    def alive(self):
        return self.p.poll() is None

    def step(self, dt=0):
        """Advance the clock by dt s and let the scheduler run exactly one more tick. False once it has ended."""
        if dt:
            self.t += dt
            self._clock()
        if self.n:
            (self.dir / f"go.{self.n}").touch()
        self.n += 1
        self.until(lambda: (self.dir / f"done.{self.n}").exists() or not self.alive(), f"tick {self.n}")
        if not self.alive():
            return False
        self.settle()
        return True

    def settle(self):  # every job the scheduler started has reported that it runs
        self.until(lambda: len(self.b.ev("P")) >= len(self.b.starts()), "the started jobs to report")

    def _pids(self, cmd):  # the pid of every run of this command ("P <cmd> <pid>")
        return [int(ln.split()[2]) for ln in self.b.lines() if ln.startswith("P ") and ln.split()[1] == cmd]

    def _ended(self, cmd):  # how many runs of it have reported their end ("E <n> <cmd>")
        return len([1 for ln in self.b.lines() if ln.startswith("E ") and ln.split()[2] == cmd])

    def exited(self, *cmds):
        """Every run of these commands has ended and its process is gone (what the next tick will see)."""
        for cmd in cmds:
            self.until(lambda c=cmd: self._ended(c) == len(self._pids(c)) > 0, f"{cmd} to end")
            self.until(lambda c=cmd: all(_dead(p) for p in self._pids(c)), f"{cmd} to be gone")

    def finish(self, *cmds, rc=0):
        for cmd in cmds:
            (self.b.state / f"finish.{cmd.split(':', 1)[-1]}").write_text(f"{rc}\n")
        self.exited(*cmds)

    def finish_running(self, rc=0):  # end every command that has started more runs than it has ended
        cmds = {ln.split()[1] for ln in self.b.lines() if ln.startswith("P ")} - {"stall"}
        todo = [c for c in sorted(cmds) if self._ended(c) < len(self._pids(c))]
        if todo:
            self.finish(*todo, rc=rc)

    def drain(self, dt=0, finishing=False, limit=300):
        """Tick until the scheduler ends (finishing: every tick first ends whatever runs); returns its output."""
        for _ in range(limit):
            if finishing:
                self.finish_running()
            if not self.step(dt):
                return self.out()
        raise AssertionError("the scheduler did not end")

    def out(self):
        return self.p.communicate(timeout=120)[0]

    def terminate(self):
        self.p.send_signal(signal.SIGTERM)
        return self.out()


def _status(b):
    return dict(kv.split("=") for kv in (b.run_dir() / "status").read_text().split())


def _warm(r, ticks=4, dt=15):  # readings 15 s apart
    for _ in range(ticks):
        r.step(dt)


def _opp(b):
    return [ln.split()[1] for ln in b.lines() if ln.startswith("O ")]


def _started(b):
    return [s[2] for s in b.starts()]


def _meta(b):
    return dict(kv.split("=") for kv in (b.run_dir() / "meta").read_text().split())


def _end(b, r, cmd, rc=0):  # a run that was killed wrote no end line: wait for its process, not for the line
    (b.state / f"finish.{cmd}").write_text(f"{rc}\n")
    r.until(lambda: bool(r._pids(cmd)) and all(_dead(p) for p in r._pids(cmd)), f"{cmd} to be gone")


def _box(tmp_path, avail=18.0, cores=1.0, c_n=2, c_mem="3", env=None, extra=(), head=True, load=None, ramp=0):
    b = Batch(tmp_path)
    if load is not None:
        b.load(load)
    (b.tmp / "state" / "mem").write_text("20\n")
    b.cpu(cores)
    b.mem_avail(avail)
    b.env["SP2_BATCH_OPP_RAMP_S"] = str(ramp)  # (0 but in the ramp tests; the others start the opportunistic job beside a job that has long peaked)
    b.add("x", 2, 30, "h", "out", "--mem", "8")
    b.add("x", c_n, 20, "c", "out", "--mem", c_mem)
    if head:
        b.add("x", c_n + 1, 5, "w", "out", "--mem", "6")  # the head: wider than C, its charge fits only alone
    for n, est, name, mem in extra:
        b.add("x", n, est, name, "out", "--mem", mem)
    return b, Run(b, env=env)
