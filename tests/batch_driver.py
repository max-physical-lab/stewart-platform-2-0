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
import signal
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BATCH = ROOT / "tools" / "cloud-batch.sh"
T0 = 1_000_000

STUB_RUN = r"""#!/bin/bash
shift; n=$1; shift                      # -w n [--assets AH] [--mem GB] [--lane-prio N] [--opp] ref cmd paths…
opp=
while [ "${1#--}" != "$1" ]; do
  case $1 in --opp) opp=1; shift; continue ;; esac
  case $1 in --assets) echo "A $2" >> "$STUB_EVENTS" ;; --mem) echo "M $2" >> "$STUB_EVENTS" ;; --lane-prio) echo "L $2" >> "$STUB_EVENTS" ;; esac
  shift 2
done
cmd=$2; name=${cmd#*:}
[ -z "$opp" ] || echo "O $cmd" >> "$STUB_EVENTS"
case $cmd in
  down:*) touch "$STUB_STATE/down" ;;
  downstay:*) touch "$STUB_STATE/down" "$STUB_STATE/stay" ;;
  once69:*) if [ ! -e "$STUB_STATE/tried.$name" ]; then
      : > "$STUB_STATE/tried.$name"; touch "$STUB_STATE/down"
      echo "S $n $cmd" >> "$STUB_EVENTS"; echo "C $cmd $(pwd -P)" >> "$STUB_EVENTS"; echo "P $cmd $$" >> "$STUB_EVENTS"
      echo "E $n $cmd" >> "$STUB_EVENTS"; exit 69; fi ;;
esac
echo "S $n $cmd" >> "$STUB_EVENTS"; echo "C $cmd $(pwd -P)" >> "$STUB_EVENTS"; echo "P $cmd $$" >> "$STUB_EVENTS"
case $cmd in
  stall) echo "one line"; exec sleep 3600 ;;
  fail) echo "E $n $cmd" >> "$STUB_EVENTS"; exit 7 ;;
  fail69) echo "E $n $cmd" >> "$STUB_EVENTS"; exit 69 ;;
  gone:*) echo "cloud-ship: SET-GONE: the build products abc this job was queued with are no longer in S3 (1 missing, first objects/ab web/assets/a.json)"
    echo "E $n $cmd" >> "$STUB_EVENTS"; exit 66 ;;
esac
echo working
[ ! -e "$STUB_STATE/peak.$name" ] || cat "$STUB_STATE/peak.$name"  # what the box's job.sh appends to a job's log (tools/cloud-job.sh)
until [ -e "$STUB_STATE/finish.$name" ]; do sleep 0.01; done
rc=$(cat "$STUB_STATE/finish.$name"); echo "E $n $cmd" >> "$STUB_EVENTS"; exit "${rc:-0}"
"""
STUB_UP = r"""#!/bin/bash
echo "up${1:+ $*}" >> "$STUB_EVENTS"
case "${1:-}" in
  -t) case "$2" in  # the box of that size comes up: its shape lands where cloud-up leaves it
        c8g.16xlarge) echo 64 > "$SP2_CLOUD_STATE/vcpu"; echo 128 > "$SP2_CLOUD_STATE/mem"; echo "$2" > "$SP2_CLOUD_STATE/type" ;;
        c8g.4xlarge) echo 16 > "$SP2_CLOUD_STATE/vcpu"; echo 32 > "$SP2_CLOUD_STATE/mem"; echo "$2" > "$SP2_CLOUD_STATE/type" ;;
      esac ;;
  --check) [ ! -e "$STUB_STATE/down" ] && { [ ! -e "$STUB_STATE/uptime" ] || cat "$STUB_STATE/uptime"; } ;;  # (the box's uptime in s, when the test set one)
  "") [ -e "$STUB_STATE/budget" ] && { echo "cloud-up: refused: the estimated spend \$10.00 has reached the \$10 budget (CLOUD_CAP)" >&2; exit 1; }
      [ -e "$STUB_STATE/quota" ] && { echo "An error occurred (MaxSpotInstanceCountExceeded) when calling RunInstances" >&2; exit 1; }
      [ ! -e "$STUB_STATE/stay" ] && rm -f "$STUB_STATE/down" ;;  # a plain `up` starts a stopped box (fails while it "stays" gone)
esac
"""


# The size picker: prints $STUB_SIZE_TYPE (nothing and exit 1 when unset, as when AWS would not say the quota) and logs its arguments.
STUB_SIZE = r"""#!/bin/bash
echo "size $*" >> "$STUB_EVENTS"
[ -n "${STUB_SIZE_TYPE:-}" ] && echo "$STUB_SIZE_TYPE"
"""


# The box's CPU counters (tools/cloud-cpu.sh): "<busy jiffies> <total jiffies>" accumulated on the scheduler's fake clock at the cores the test sets
# ($STUB_STATE/cpu.cores) since the previous reading, 100 jiffies a core-second. $STUB_STATE/cpu.off: the reading fails (no ssh).
STUB_CPU = r"""#!/bin/bash
[ ! -e "$STUB_STATE/cpu.off" ] || exit 1
t=$(cat "$SP2_BATCH_CLOCK"); cores=$(cat "$STUB_STATE/cpu.cores" 2>/dev/null || echo 0); nv=$(cat "$SP2_CLOUD_STATE/vcpu")
read -r lt b c < "$STUB_STATE/cpu.acc" 2>/dev/null || { lt=$t b=0 c=0; }
read -r b c <<< "$(awk -v d=$(( (t - lt) * 100 )) -v b="$b" -v c="$c" -v cores="$cores" -v nv="$nv" 'BEGIN { printf "%d %d", b + d * cores, c + d * nv }')"
echo "$t $b $c" > "$STUB_STATE/cpu.acc"
# memory (kB): $STUB_STATE/mem.avail = the GB available; the box's total is the state's `mem` (GB). Not set: the reading has no memory fields.
# and the load (loadavg x 100): $STUB_STATE/cpu.load, else the cores burned
if [ -e "$STUB_STATE/mem.avail" ]; then echo "$b $c $(( $(cat "$SP2_CLOUD_STATE/mem") * 1048576 )) $(awk -v g="$(cat "$STUB_STATE/mem.avail")" 'BEGIN { printf "%d", g * 1048576 }') $(awk -v l="$(cat "$STUB_STATE/cpu.load" 2>/dev/null || echo "$cores")" 'BEGIN { printf "%d", l * 100 }')"; else echo "$b $c"; fi
# and the CPU of the job units ("J <unit id> <usec>", tools/cloud-cpu-remote.sh): $STUB_STATE/jcpu.lines as the test left it
[ ! -e "$STUB_STATE/jcpu.lines" ] || cat "$STUB_STATE/jcpu.lines"
"""


class Batch:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        (tmp / "cpu.sh").write_text(STUB_CPU)
        (tmp / "run.sh").write_text(STUB_RUN)
        (tmp / "up.sh").write_text(STUB_UP)
        (tmp / "size.sh").write_text(STUB_SIZE)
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
