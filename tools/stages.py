"""A long job as named stages with a log each, a status file, a heartbeat, and a stall watchdog.

`run NAME [--from N] [--stall MIN] [--tick S]` runs PIPELINES[NAME]'s stages in order and stops at the first failure; `exec [NAME] --
cmd …` runs any one command the same way (tools/lane.sh does, for every job). Nothing goes to /dev/null: a stage's output (its stdout
to ours, its stderr to ours, both in the log) is `design/out/stages/NAME/NN-stage.log` and `status JSON` beside it (atomically rewritten every tick) says which stage runs, since when, its
output bytes, the CPU seconds of its whole process tree, how long it has been idle, exit codes, the commit and whether the tree was dirty.

Streams: when our fd 1 and fd 2 are one open file (the caller ran `2>&1`, or both are one terminal) the job's stdout and stderr share one
pipe, so the log and the caller see its write order exactly. When the caller keeps them apart, each stream has its own pipe and pump: each
stream's own order is exact, but the order between the two streams (in the log and on the caller's side) is decided by the pumps' scheduling.
A log write that fails (a full disk) does not stop the job: the output is still drained and passed on, and the stage ends failed with `log_error`.
A log is complete only when both of the job's streams reached EOF: a pipe a detached descendant (setsid) keeps open past the group's death fails the stage the same way, and nothing later is written to that log.

Stall: a stage whose log has not grown AND whose tree used no CPU for `--stall` minutes (default 30) is hung, not busy (a silent stage
burning CPU is `silent, busy`; a SIGSTOPped one, the lane's memory watchdog, is `PAUSED`): its group is killed, rc 124, the pipeline stops.
SIGTERM/SIGINT kill the stage's group (`interrupted`). A runner killed with SIGKILL cannot: its stage's group keeps running with the
stage's status still `running`, so every `run` first reaps such groups (`reap_orphans`: the group's leader must still be the process
recorded, same pid and start time). Every runner is in /tmp/sp2-jobs while alive: `ps` lists what runs on this machine,
and the same job already running is refused at the same commit (DUP_RC 17; SP2_ALLOW_DUP=1 overrides) or reported at another.
`status NAME` prints a pipeline's status JSON; `list` names the pipelines.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT))  # the repo's core package (durable writes; core.proc: the group kill both runners share)
from core import durable

OUT = ROOT / "design" / "out" / "stages"
STALLED_RC = 124
LOG_RC = 74  # EX_IOERR: the job ran, its log could not be written
DUP_RC = 17
PUMP_JOIN_S = 5  # how long the pumps are waited for once the stage's group is dead; a pump still reading after it is held open by a detached process

from core.proc import group_alive, kill_group, leader_start
from jobreg import _now, duplicates, jobs_table, register  # beside this file: tools/ is not a package
import jobrec
import estimate
import estimate_history

SPACE = [  # the motion space and what is derived from it (was `npm run space`, one && chain)
    "npm run limits",
    "npm run clearance",
    "uv run python -m space space",
    "uv run python -m space.constrain",
    "uv run python -m control.envelope",
    "npm run lag",  # the ball lag product: the built stewart XML and the motion space's stamp it is fitted on
]
PIPELINES = {
    "space": SPACE,
    "assets": ["npm run build", "npm run servo", *SPACE, "npm run delivery"],  # (was `npm run assets`)
    "test": [
        "uv run pytest -q -rs -m '' -n auto --dist worksteal",  # (was `npm test`: pytest && node)
        "sh tools/node-test.sh --test-concurrency=$(uv run python -m space.cores) tests/*.test.mjs",
    ],
    "fw-test": [
        "make -C firmware/g474 test",  # (was `npm run fw:test`)
        "uv run pytest -q -m '' -n auto tests/test_g474c_dsp.py tests/test_g474c_scenarios.py tests/test_g474c_wire.py tests/test_g474c_app.py "
        "tests/test_g474c_canbits.py tests/test_g474c_real.py tests/test_g474c_admit.py tests/test_g474c_provision.py tests/test_g474c_safety.py",
    ],
}


def tree_info(pid: int) -> tuple[float, bool]:
    """(CPU seconds used so far by `pid` and all its descendants, whether any of them is stopped: the lane's memory watchdog SIGSTOPs
    a job's tree, and a paused job is neither hung nor busy). (0, False) when it is gone."""
    try:
        txt = subprocess.run(["ps", "-axo", "pid=,ppid=,stat=,time="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return 0.0, False
    kids: dict[int, list[int]] = {}
    cpu: dict[int, float] = {}
    stopped: set[int] = set()
    for line in txt.splitlines():
        f = line.split()
        if len(f) == 4 and f[0].isdigit() and f[1].isdigit():
            kids.setdefault(int(f[1]), []).append(int(f[0]))
            cpu[int(f[0])] = _hms(f[3])
            if f[2].startswith("T"):
                stopped.add(int(f[0]))
    total, todo, seen = 0.0, [pid], set()
    while todo:
        p = todo.pop()
        seen.add(p)
        total += cpu.get(p, 0.0)
        todo += kids.get(p, [])
    return total, bool(seen & stopped)


def _hms(s: str) -> float:
    """ps's TIME: [dd-][hh:]mm:ss[.cc]."""
    days, _, rest = s.rpartition("-")
    sec = 0.0
    for part in rest.split(":"):
        sec = sec * 60 + float(part)
    return sec + (float(days) * 86400 if days else 0.0)


def provenance() -> dict:
    def git(*a):
        return subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, text=True).stdout.strip()

    return {"commit": git("rev-parse", "--short", "HEAD"), "dirty": bool(git("status", "--porcelain"))}


class Status:
    def __init__(self, name: str, cmds: list[str], out: Path):
        self.path = out / "status.json"
        self.data = {
            "name": name,
            "pid": os.getpid(),
            "state": "running",
            "started": _now(),
            **provenance(),
            "stages": [{"n": i + 1, "cmd": c, "state": "pending", "log": f"{i + 1:02d}-{_slug(c)}.log"} for i, c in enumerate(cmds)],
        }

    def save(self) -> None:
        self.data["heartbeat"] = _now()  # (the jobs table reads its age: a runner whose tick stopped is not making progress)
        _write_status(self.path, self.data)


def _write_status(path: Path, data: dict) -> None:
    durable.replace_file(path, json.dumps(data, indent=1).encode(), fullsync=False)  # (a reader never sees half of it)


def _slug(cmd: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in cmd.replace("uv run python -m ", "").replace("npm run ", ""))[:40].strip("-")


def run_stage(st: Status, s: dict, out: Path, tick: float, stall: float, cwd: Path = ROOT) -> int:
    """One stage under the heartbeat; its exit code (STALLED_RC if the watchdog killed it, 128+signal if interrupted, LOG_RC if the job
    ran but its log could not be written: the stage fails and `log_error` says why)."""
    log = out / s["log"]
    t0 = time.time()
    s.update(state="running", started=_now(), bytes=0, cpu_s=0.0, silent_s=0.0)
    interrupted: list[int] = []
    log_errors: list[str] = []  # (the log's write, close and pipe errors: the job is still drained, and the stage fails)
    _std_fds_valid()
    fh = open(log, "wb")
    try:
        merged = _same_open_file(1, 2)  # the caller ran 2>&1 (or both are one terminal): one pipe keeps the job's own order
        proc = subprocess.Popen(
            ["sh", "-c", s["cmd"]],
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT if merged else subprocess.PIPE,
            start_new_session=True,
            env={**os.environ, "PYTHONUNBUFFERED": "1", "SP2_STAGED": "1"},
        )
        # The group is the stage's own session (pgid == its leader's pid). Recorded now, so a runner killed before the next tick still
        # leaves reap_orphans what it needs: the group, and the leader's start time (a pid is reused, the start time is not).
        s.update(pid=proc.pid, pgid=proc.pid, leader_started=leader_start(proc.pid))
        st.save()
        counted = [0]  # bytes through the pumps: the job's output, whether or not the log took it (so a busy job is not a stalled one)
        lock = threading.Lock()  # (the pumps share the log and the count)
        streams = [(proc.stdout, 1)] if merged else [(proc.stdout, 1), (proc.stderr, 2)]
        pumps = [threading.Thread(target=_pump, args=(src, fd, fh, counted, lock, log_errors), daemon=True) for src, fd in streams]
        for pump in pumps:
            pump.start()

        def stop(sig, _frame):
            interrupted.append(sig)
            _kill(proc)

        old = {sg: signal.signal(sg, stop) for sg in (signal.SIGTERM, signal.SIGINT)}
        last_size, last_cpu, last_progress = 0, 0.0, t0
        try:
            while True:
                try:
                    rc = proc.wait(timeout=tick)
                    break
                except subprocess.TimeoutExpired:
                    pass
                now = time.time()
                size = counted[0]
                cpu, paused = tree_info(proc.pid)
                grew_log, grew_cpu = size > last_size, cpu - last_cpu > 0.02 * tick
                if grew_log or grew_cpu or paused:  # (a paused job is waiting its turn, not hung)
                    last_progress = now
                last_size, last_cpu = size, cpu
                silent = now - last_progress
                s.update(bytes=size, cpu_s=round(cpu, 1), silent_s=round(silent, 1), elapsed_s=round(now - t0, 1))
                st.save()
                what = "writing" if grew_log else "PAUSED (SIGSTOP)" if paused else "silent, busy" if grew_cpu else "silent, idle"
                say(f"[{st.data['name']}] {s['n']}/{len(st.data['stages'])} {s['cmd']}  {now - t0:.0f}s  out {size}B  cpu {cpu:.0f}s  {what}  (idle {silent:.0f}s)")
                if silent >= stall:
                    s["state"] = "stalled"
                    _kill(proc)
                    proc.wait()
                    for pump in pumps:
                        pump.join(PUMP_JOIN_S)
                    say(f"[{st.data['name']}] STALLED: {s['cmd']} wrote nothing and used no CPU for {silent:.0f}s: killed")
                    rc = STALLED_RC
                    break
        finally:
            for sg, h in old.items():
                signal.signal(sg, h)
            kill_group(proc.pid, proc)  # (this runner never leaves its stage's group behind: nor a grandchild it started)
        _drain(pumps, lock, log_errors)
    finally:
        try:
            fh.close()
        except OSError as e:
            log_errors.append(f"closing the log: {e}")
    if interrupted:
        s["state"] = "interrupted"
        s["signal"] = interrupted[0]
        return 128 + interrupted[0]
    if log_errors:
        s["log_error"] = "; ".join(log_errors)
        say(f"[{st.data['name']}] {s['cmd']}: the log {log} is incomplete: {s['log_error']}")
        return rc or LOG_RC
    return rc


def say(msg: str) -> None:
    """Heartbeat and summaries: stderr, so the job's own output on stdout stays exactly the job's."""
    print(msg, file=sys.stderr, flush=True)


def _std_fds_valid() -> None:
    """Fds 0-2 valid before the log is opened: a closed one is pointed at /dev/null. Otherwise the log, the lowest free fd, becomes fd 1 or 2,
    and each chunk reaches it twice (through the pump, and again through the stream itself)."""
    dev = None
    for n in (0, 1, 2):
        try:
            os.fstat(n)
        except OSError:
            dev = os.open(os.devnull, os.O_RDWR) if dev is None else dev
            os.dup2(dev, n)
    if dev is not None and dev > 2:
        os.close(dev)


def _drain(pumps: list, lock: threading.Lock, log_errors: list[str]) -> None:
    """After the stage's group is dead, wait for its pumps. One still reading after PUMP_JOIN_S is held open by a detached process (a setsid'd
    descendant kept the pipe): the log cannot take the rest of that stream, so the log is marked incomplete (the stage fails) and no later chunk is
    written to it. The stream is still read and passed on, so the job never blocks."""
    for pump in pumps:
        pump.join(PUMP_JOIN_S)
    if any(pump.is_alive() for pump in pumps):
        with lock:  # (the pumps check log_errors under this lock before each write: nothing reaches the log after this)
            log_errors.append("output pipe still held open by a detached process: the log has no output after this point")


def _same_open_file(a: int, b: int) -> bool:
    """Whether fds a and b are one open file or pipe (the caller merged them)."""
    try:
        return os.path.samestat(os.fstat(a), os.fstat(b))
    except OSError:
        return False


def _pump(src, fd: int, fh, counted: list, lock: threading.Lock, log_errors: list[str]) -> None:
    """One of the job's streams, to the log and to our own fd (1 or 2) as the bytes come. A log write that fails is recorded once and
    the log takes no more bytes, but the stream is still read and passed on, so the job never blocks on a full pipe."""
    while chunk := src.read1(65536):
        with lock:
            counted[0] += len(chunk)
            if not log_errors:
                try:
                    fh.write(chunk)
                    fh.flush()
                except (OSError, ValueError) as e:  # (a full disk or a quota: the stage fails with this, and the job still runs to its end)
                    log_errors.append(f"writing the log: {e}")
        try:
            os.write(fd, chunk)
        except OSError:  # (the reader of our stdout went away: the log still has it all)
            pass


def _kill(proc: subprocess.Popen) -> None:
    kill_group(proc.pid, proc)


def _alive(pid) -> bool:
    if not isinstance(pid, int):
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # (another user's process: it exists)
        pass
    return True


def reap_orphans() -> list[str]:
    """Kill the stage groups that a dead runner left running (its status still says `running`), and mark those stages `reaped`. A
    group is killed only when its leader is the recorded process (same pid and start time); a group whose leader is gone is left alone
    (the pid may be reused). Returns one line per record it touched."""
    msgs = []
    for f in sorted(OUT.glob("**/status.json")) if OUT.is_dir() else []:
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if _alive(d.get("pid")):  # (a live runner owns its stages)
            continue
        changed = False
        for s in d.get("stages", []):
            pgid = s.get("pgid")
            if s.get("state") != "running" or not pgid:
                continue
            if not group_alive(pgid):
                note = "already gone"
            elif s.get("leader_started") and leader_start(pgid) == s["leader_started"]:
                kill_group(pgid)
                note = "killed"
            else:
                msgs.append(f"{f}: stage {s.get('n')} group {pgid} left alone: its leader is not the recorded process")
                continue
            s.update(state="reaped", ended=_now())
            changed = True
            msgs.append(f"{f}: stage {s.get('n')} of the dead runner {d.get('pid')} reaped ({note}): {s.get('cmd')}")
        if changed:
            d.update(state="interrupted", ended=_now())
            _write_status(f, d)
    return msgs


def run(
    name: str,
    cmds: list[str],
    out: Path,
    first: int = 1,
    tick: float = 30.0,
    stall_min: float = 30.0,
    ident: str | None = None,
    allow_dup: bool = False,
    cwd: Path = ROOT,
    record: bool = False,
    resume_of: str | None = None,
    record_id: str | None = None,
) -> int:
    """Run `cmds` as the pipeline `name` from stage `first`; 0 when all pass, else the failing stage's code. `ident` names the job in the
    registry (default `pipeline:name`): the same ident already running on this machine is refused (DUP_RC) at the same commit and reported
    at another, unless `allow_dup`. First reaps what dead runners left running (reap_orphans)."""
    for msg in reap_orphans():
        say(f"[{name}] {msg}")
    out.mkdir(parents=True, exist_ok=True)
    st = Status(name, cmds, out)
    ident = ident or f"pipeline:{name}"
    for j in duplicates(ident):
        same = j.get("commit") == st.data["commit"] and not allow_dup
        say(
            f"[{name}] {'REFUSED' if same else 'WARNING'}: pid {j['pid']} already runs `{ident}` (commit {j.get('commit')}, since "
            f"{time.time() - j['started']:.0f}s ago, in {j['cwd']}); status {j['status']}" + ("" if not same else "  (SP2_ALLOW_DUP=1 to run it anyway)")
        )
        if same:
            return DUP_RC
    reg = register(name, ident, out, ROOT, {"commit": st.data["commit"]})
    rec, carry = None, None
    try:
        if record:  # a pipeline run is durable (state/jobs, tools/jobrec.py): a reboot leaves what `resume` needs
            sha = jobrec.head_sha(cwd)
            if resume_of:
                carry, why = jobrec.carried(resume_of, sha, cmds, first)
            if resume_of and carry is None:
                jobrec.start(name, sha, cwd, out / "status.json", *jobrec.rerun(), st.data["stages"], first, rid=record_id, resume_of=resume_of, state="interrupted", note=why)
                say(f"[{name}] not resumed: {why}")
                return jobrec.STALE_RC
            prefix, lane = jobrec.rerun()
            rec = jobrec.start(name, sha, cwd, out / "status.json", prefix, lane, st.data["stages"], first, rid=record_id, resume_of=resume_of)
        rc = run_stages(st, cmds, out, first, tick, stall_min, cwd, rec=rec, carry=carry)
    except BaseException:  # an exception ends the run for good: its record says failed, not running (else every resume relaunches it)
        jobrec.finish(rec, "failed")
        raise
    finally:
        reg.unlink(missing_ok=True)
    # A stop by SIGTERM is a machine stop (shutdown, logout) or a kill: the run stays resumable (resume relaunches it from the stage it was in).
    # A SIGINT (Ctrl-C, kill -INT) is the deliberate stop: interrupted, and never relaunched.
    stopped_by_term = any(s.get("signal") == signal.SIGTERM for s in st.data["stages"])
    jobrec.finish(rec, st.data["state"], resumable=stopped_by_term)
    return rc


def _pipeline_estimate(name: str, todo: list[dict]) -> None:
    """The pipeline's total when more than one stage is left (each stage then says its own estimate as it starts; tools/estimate.py)."""
    if len(todo) > 1:
        say(f"[{name}] {estimate.pipeline_line(name, [s['cmd'] for s in todo])}")


def run_stages(st: Status, cmds: list[str], out: Path, first: int, tick: float, stall_min: float, cwd: Path = ROOT, rec: dict | None = None, carry: list[dict] | None = None) -> int:
    name = st.data["name"]
    if carry is not None:  # a resume keeps the stages its record finished at rc 0 (jobrec.carried)
        for s, o in zip(st.data["stages"][: first - 1], carry, strict=True):
            s.update({k: v for k, v in o.items() if k not in ("n", "cmd", "log")})
    elif first > 1 and (out / "status.json").exists():  # (a manual --from keeps what the earlier stages recorded)
        old = json.loads((out / "status.json").read_text())
        for s, o in zip(st.data["stages"][: first - 1], old["stages"], strict=False):
            s.update({k: v for k, v in o.items() if k not in ("n", "cmd", "log")})
    st.save()
    todo = st.data["stages"][first - 1 :]
    _pipeline_estimate(name, todo)
    for s in todo:
        t0 = time.time()
        jobrec.progress(rec, st.data["stages"], s["n"])
        say(f"[{name}] {s['n']}/{len(cmds)} {estimate.line(s['cmd'])}")
        rc = run_stage(st, s, out, tick, stall_min * 60, cwd)
        s.update(rc=rc, ended=_now(), elapsed_s=round(time.time() - t0, 1))
        estimate_history.record_stage(name, s, os.environ.get("SP2_LANE_REQUEST"))
        if s["state"] == "running":
            s["state"] = "done" if rc == 0 else "failed"
        if rc != 0 or s["elapsed_s"] > 60 or len(cmds) > 1:  # (a quick one-command job says nothing)
            say(f"[{name}] {s['n']}/{len(cmds)} {s['cmd']}: {s['state']} rc={rc} in {s['elapsed_s']:.0f}s  ({s['log']})")
        jobrec.progress(rec, st.data["stages"])
        if rc != 0:
            st.data.update(state=s["state"], failed=s["n"], ended=_now())
            st.save()
            return rc
        st.save()
    st.data.update(state="done", ended=_now())
    st.save()
    return 0


def show(name: str, out: Path) -> int:
    p = out / "status.json"
    if not p.exists():
        print(f"{name}: no status ({p})")
        return 1
    d = json.loads(p.read_text())
    print(f"{d['name']}  {d['state']}  commit {d['commit']}{'+dirty' if d['dirty'] else ''}  runner pid {d['pid']}")
    for s in d["stages"]:
        extra = f"  out {s.get('bytes', 0)}B cpu {s.get('cpu_s', 0)}s silent {s.get('silent_s', 0)}s" if s["state"] == "running" else ""
        print(f"  {s['n']:>2} {s['state']:<11} {s.get('elapsed_s', 0):>8.0f}s  {s['cmd']}{extra}")
        if s["state"] == "running" and "started" in s:
            print(f"      {estimate.progress(s['cmd'], time.time() - s['started'])}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    cmd = []
    if "--" in argv:  # `exec [options] -- command …`: everything after is the job's own argv
        i = argv.index("--")
        argv, cmd = argv[:i], argv[i + 1 :]
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("verb", choices=("run", "exec", "status", "list", "ps", "jobs", "resume"))
    ap.add_argument("name", nargs="?")
    ap.add_argument("--from", dest="first", type=int, default=1)
    ap.add_argument("--stall", type=float, default=30.0, help="minutes without log growth and CPU before a stage is killed")
    ap.add_argument("--tick", type=float, default=30.0, help="seconds between heartbeats")
    ap.add_argument("--resume-of", help="(internal) the interrupted record this run resumes: its finished stages are kept")
    ap.add_argument("--record-id", help="(internal) the record this run writes: a resume's queued one")
    ap.add_argument("--dry", action="store_true", help="resume: say what would be relaunched, change nothing")
    ap.add_argument("--json", action="store_true", help="jobs: machine-readable")
    ap.add_argument("--limit", type=int, default=30, help="jobs: the newest N records")
    a = ap.parse_args(argv)
    allow = bool(os.environ.get("SP2_ALLOW_DUP"))
    if a.verb == "list":
        for n, c in PIPELINES.items():
            print(f"{n}: {len(c)} stages")
        return 0
    if a.verb == "ps":
        return jobs_table()
    if a.verb == "jobs":
        return jobrec.table(a.json, a.limit)
    if a.verb == "resume":
        return jobrec.resume(PIPELINES, a.dry)
    if a.verb == "exec":
        if not cmd:
            ap.error("exec needs `-- command …`")
        if os.environ.get("SP2_STAGED"):  # already under a runner (the lane's, or a pipeline's): one watcher, not two
            os.execvp(cmd[0], cmd)
        line = shlex.join(cmd)
        name = a.name or _slug(line) or "job"
        out = OUT / "jobs" / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}-{os.getpid()}"
        return run(name, [line], out, 1, a.tick, a.stall, ident=line, allow_dup=allow, cwd=Path.cwd())  # the caller's tree (lane.sh's hand-over runs main's stages.py)
    if a.name not in PIPELINES:
        ap.error(f"name one of {', '.join(PIPELINES)}")
    out = OUT / a.name
    if a.verb == "status":
        return show(a.name, out)
    return run(a.name, PIPELINES[a.name], out, a.first, a.tick, a.stall, allow_dup=allow, record=True, resume_of=a.resume_of, record_id=a.record_id)


if __name__ == "__main__":
    sys.exit(main())
