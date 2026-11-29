"""A long job as named stages with a log each, a status file, a heartbeat, and a stall watchdog.

`run NAME [--from N] [--stall MIN] [--tick S]` runs PIPELINES[NAME]'s stages in order and stops at the first failure; `exec [NAME] --
cmd …` runs any one command the same way (tools/lane.sh does, for every job). Nothing goes to /dev/null: a stage's output is
`design/out/stages/NAME/NN-stage.log` and `status.json` beside it (atomically rewritten every tick) says which stage runs, since when, its
log bytes, the CPU seconds of its whole process tree, how long it has been idle, exit codes, the commit and whether the tree was dirty.

Stall: a stage whose log has not grown AND whose tree used no CPU for `--stall` minutes (default 30) is hung, not busy (a silent stage
burning CPU is `silent, busy`; a SIGSTOPped one, the lane's memory watchdog, is `PAUSED`): its group is killed, rc 124, the pipeline stops.
SIGTERM/SIGINT kill the stage's group (`interrupted`). Every runner is in /tmp/sp2-jobs while alive: `ps` lists what runs on this machine,
and the same job already running is refused at the same commit (DUP_RC 17; SP2_ALLOW_DUP=1 overrides) or reported at another.
`status NAME` prints a pipeline's status.json; `list` names the pipelines.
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
OUT = ROOT / "design" / "out" / "stages"
STALLED_RC = 124
DUP_RC = 17

from jobreg import _now, duplicates, jobs_table, register  # noqa: E402  (beside this file: tools/ is not a package)

SPACE = [  # the motion space and what is derived from it (was `npm run space`, one && chain)
    "npm run limits",
    "npm run clearance",
    "uv run python -m space space",
    "uv run python -m twin.constrain",
    "uv run python -m balance.envelope",
]
PIPELINES = {
    "space": SPACE,
    # (was `npm run assets`); the stream budget table last: it reads rig, stewart.xml, servo, delivery and motion_space (host/budgettable.py
    # INPUTS). It was in no stage, so no deploy had one and the real machine's stream was refused "no budget_table.npz"
    "assets": ["npm run build", "npm run servo", *SPACE, "npm run delivery", "uv run python -m host.budgettable"],
    "test": ["uv run pytest -q -rs -m '' -n auto --dist worksteal",  # (was `npm test`: pytest && node)
             "sh tools/node-test.sh --test-concurrency=$(uv run python -m space.cores) tests/*.test.mjs"],
    "fw-test": ["make -C firmware/g474 test",  # (was `npm run fw:test`)
                "uv run pytest -q -m '' -n auto tests/test_g474c_dsp.py tests/test_g474c_cosim.py tests/test_g474c_wire.py tests/test_g474c_app.py "
                "tests/test_g474c_canbits.py tests/test_g474c_real.py tests/test_g474c_admit.py tests/test_g474c_provision.py tests/test_g474c_safety.py"],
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
        self.data = {"name": name, "pid": os.getpid(), "state": "running", "started": _now(), **provenance(), "stages": [
            {"n": i + 1, "cmd": c, "state": "pending", "log": f"{i + 1:02d}-{_slug(c)}.log"} for i, c in enumerate(cmds)]}

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1))
        tmp.replace(self.path)  # (a reader never sees half of it)


def _slug(cmd: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in cmd.replace("uv run python -m ", "").replace("npm run ", ""))[:40].strip("-")


def run_stage(st: Status, s: dict, out: Path, tick: float, stall: float, cwd: Path = ROOT) -> int:
    """One stage under the heartbeat; its exit code (STALLED_RC if the watchdog killed it, 128+signal if interrupted)."""
    log = out / s["log"]
    t0 = time.time()
    s.update(state="running", started=_now(), bytes=0, cpu_s=0.0, silent_s=0.0)
    interrupted: list[int] = []
    with open(log, "wb") as fh:
        proc = subprocess.Popen(["sh", "-c", s["cmd"]], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
                                env={**os.environ, "PYTHONUNBUFFERED": "1", "SP2_STAGED": "1"})
        counted = [0]  # bytes through the pump: the log's size and what the caller sees are the same stream
        pump = threading.Thread(target=_pump, args=(proc.stdout, fh, counted), daemon=True)
        pump.start()

        def stop(sig, _frame):
            interrupted.append(sig)
            _kill(proc)

        old = {sg: signal.signal(sg, stop) for sg in (signal.SIGTERM, signal.SIGINT)}
        s["pid"] = proc.pid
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
                say(f"[{st.data['name']}] {s['n']}/{len(st.data['stages'])} {s['cmd']}  {now - t0:.0f}s  log {size}B  cpu {cpu:.0f}s  {what}  (idle {silent:.0f}s)")
                if silent >= stall:
                    s["state"] = "stalled"
                    _kill(proc)
                    proc.wait()
                    pump.join(5)
                    say(f"[{st.data['name']}] STALLED: {s['cmd']} wrote nothing and used no CPU for {silent:.0f}s: killed")
                    return STALLED_RC
        finally:
            for sg, h in old.items():
                signal.signal(sg, h)
    pump.join(5)
    if interrupted:
        s["state"] = "interrupted"
        return 128 + interrupted[0]
    return rc


def say(msg: str) -> None:
    """Heartbeat and summaries: stderr, so the job's own output on stdout stays exactly the job's."""
    print(msg, file=sys.stderr, flush=True)


def _pump(src, fh, counted: list) -> None:
    """The job's output to its log and to our stdout as it comes."""
    while chunk := src.read1(65536):
        fh.write(chunk)
        fh.flush()
        counted[0] += len(chunk)
        try:
            os.write(1, chunk)
        except OSError:  # (the reader of our stdout went away: the log still has it all)
            pass


def _kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)


def run(name: str, cmds: list[str], out: Path, first: int = 1, tick: float = 30.0, stall_min: float = 30.0, ident: str | None = None,
        allow_dup: bool = False, cwd: Path = ROOT) -> int:
    """Run `cmds` as the pipeline `name` from stage `first`; 0 when all pass, else the failing stage's code. `ident` names the job in the
    registry (default `pipeline:name`): the same ident already running on this machine is refused (DUP_RC) at the same commit and reported
    at another, unless `allow_dup`."""
    out.mkdir(parents=True, exist_ok=True)
    st = Status(name, cmds, out)
    ident = ident or f"pipeline:{name}"
    for j in duplicates(ident):
        same = j.get("commit") == st.data["commit"] and not allow_dup
        say(f"[{name}] {'REFUSED' if same else 'WARNING'}: pid {j['pid']} already runs `{ident}` (commit {j.get('commit')}, since "
              f"{time.time() - j['started']:.0f}s ago, in {j['cwd']}); status {j['status']}" + ("" if not same else "  (SP2_ALLOW_DUP=1 to run it anyway)"))
        if same:
            return DUP_RC
    reg = register(name, ident, out, ROOT, {"commit": st.data["commit"]})
    try:
        return _run_stages(st, cmds, out, first, tick, stall_min, cwd)
    finally:
        reg.unlink(missing_ok=True)


def _run_stages(st: Status, cmds: list[str], out: Path, first: int, tick: float, stall_min: float, cwd: Path = ROOT) -> int:
    name = st.data["name"]
    if first > 1 and (out / "status.json").exists():  # (a resume keeps what the earlier stages recorded)
        old = json.loads((out / "status.json").read_text())
        for s, o in zip(st.data["stages"][: first - 1], old["stages"]):
            s.update({k: v for k, v in o.items() if k not in ("n", "cmd", "log")})
    st.save()
    for s in st.data["stages"][first - 1:]:
        t0 = time.time()
        rc = run_stage(st, s, out, tick, stall_min * 60, cwd)
        s.update(rc=rc, ended=_now(), elapsed_s=round(time.time() - t0, 1))
        if s["state"] == "running":
            s["state"] = "done" if rc == 0 else "failed"
        if rc != 0 or s["elapsed_s"] > 60 or len(cmds) > 1:  # (a quick one-command job says nothing)
            say(f"[{name}] {s['n']}/{len(cmds)} {s['cmd']}: {s['state']} rc={rc} in {s['elapsed_s']:.0f}s  ({s['log']})")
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
        extra = f"  log {s.get('bytes', 0)}B cpu {s.get('cpu_s', 0)}s silent {s.get('silent_s', 0)}s" if s["state"] == "running" else ""
        print(f"  {s['n']:>2} {s['state']:<11} {s.get('elapsed_s', 0):>8.0f}s  {s['cmd']}{extra}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    cmd = []
    if "--" in argv:  # `exec [options] -- command …`: everything after is the job's own argv
        i = argv.index("--")
        argv, cmd = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("verb", choices=("run", "exec", "status", "list", "ps"))
    ap.add_argument("name", nargs="?")
    ap.add_argument("--from", dest="first", type=int, default=1)
    ap.add_argument("--stall", type=float, default=30.0, help="minutes without log growth and CPU before a stage is killed")
    ap.add_argument("--tick", type=float, default=30.0, help="seconds between heartbeats")
    a = ap.parse_args(argv)
    allow = bool(os.environ.get("SP2_ALLOW_DUP"))
    if a.verb == "list":
        for n, c in PIPELINES.items():
            print(f"{n}: {len(c)} stages")
        return 0
    if a.verb == "ps":
        return jobs_table()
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
    return run(a.name, PIPELINES[a.name], out, a.first, a.tick, a.stall, allow_dup=allow)


if __name__ == "__main__":
    sys.exit(main())
