"""A long job as named stages with a log each, a status file, a heartbeat, and a stall watchdog.

`uv run python tools/stages.py run NAME [--from N] [--stall MIN] [--tick S]` runs the stages of PIPELINES[NAME] in order and stops at the
first failure. Nothing goes to /dev/null: each stage's output is `design/out/stages/NAME/NN-stage.log`, and `status.json` beside them
says, atomically rewritten every tick, which stage runs, since when, how many bytes it has written, how long it has been silent, the
CPU seconds of its whole process tree, and (finished stages) the exit code and wall time. A line of the same goes to stdout.

Stall: a stage whose log has not grown AND whose process tree has used no CPU for `--stall` minutes (default 30) is hung, not busy
(a silent stage that burns CPU is only reported as `busy, silent`): its process group is killed, the stage is `stalled` (rc 124) and
the pipeline stops. SIGTERM/SIGINT kill the stage's group and leave `interrupted`. `--from N` resumes at stage N (earlier logs stay).

`status NAME` prints status.json as a table; `list` names the pipelines. The commit and whether the tree was dirty are in status.json.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "design" / "out" / "stages"
STALLED_RC = 124

SPACE = [  # the motion space and what is derived from it (was `npm run space`, one && chain)
    "npm run limits",
    "npm run clearance",
    "uv run python -m space space",
    "uv run python -m twin.constrain",
    "uv run python -m balance.envelope",
    "uv run python -m catching.heave",
    "uv run python -m catching.lateral",
    "uv run python -m catching.tiltreach",
    "uv run python -m returning.sheet",
    "uv run python -m balance.contacts",
]
PIPELINES = {
    "space": SPACE,
    "assets": ["npm run build", "npm run servo", *SPACE, "npm run delivery"],  # (was `npm run assets`)
}


def _now() -> float:
    return round(time.time(), 1)


def tree_cpu(pid: int) -> float:
    """CPU seconds used so far by `pid` and all its descendants (0 when it is gone)."""
    try:
        txt = subprocess.run(["ps", "-axo", "pid=,ppid=,time="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return 0.0
    kids: dict[int, list[int]] = {}
    cpu: dict[int, float] = {}
    for line in txt.splitlines():
        f = line.split()
        if len(f) == 3 and f[0].isdigit() and f[1].isdigit():
            kids.setdefault(int(f[1]), []).append(int(f[0]))
            cpu[int(f[0])] = _hms(f[2])
    total, todo = 0.0, [pid]
    while todo:
        p = todo.pop()
        total += cpu.get(p, 0.0)
        todo += kids.get(p, [])
    return total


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


def run_stage(st: Status, s: dict, out: Path, tick: float, stall: float) -> int:
    """One stage under the heartbeat; its exit code (STALLED_RC if the watchdog killed it, 128+signal if interrupted)."""
    log = out / s["log"]
    t0 = time.time()
    s.update(state="running", started=_now(), bytes=0, cpu_s=0.0, silent_s=0.0)
    interrupted: list[int] = []
    with open(log, "wb") as fh:
        proc = subprocess.Popen(["sh", "-c", s["cmd"]], cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)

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
                size, cpu = log.stat().st_size, tree_cpu(proc.pid)
                grew_log, grew_cpu = size > last_size, cpu - last_cpu > 0.02 * tick
                if grew_log or grew_cpu:
                    last_progress = now
                last_size, last_cpu = size, cpu
                silent = now - last_progress
                s.update(bytes=size, cpu_s=round(cpu, 1), silent_s=round(silent, 1), elapsed_s=round(now - t0, 1))
                st.save()
                what = "writing" if grew_log else "silent, busy" if grew_cpu else "silent, idle"
                print(f"[{st.data['name']}] {s['n']}/{len(st.data['stages'])} {s['cmd']}  {now - t0:.0f}s  log {size}B  cpu {cpu:.0f}s  {what}  (idle {silent:.0f}s)",
                      flush=True)
                if silent >= stall:
                    s["state"] = "stalled"
                    _kill(proc)
                    proc.wait()
                    print(f"[{st.data['name']}] STALLED: {s['cmd']} wrote nothing and used no CPU for {silent:.0f}s: killed", flush=True)
                    return STALLED_RC
        finally:
            for sg, h in old.items():
                signal.signal(sg, h)
    if interrupted:
        s["state"] = "interrupted"
        return 128 + interrupted[0]
    return rc


def _kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)


def run(name: str, cmds: list[str], out: Path, first: int = 1, tick: float = 30.0, stall_min: float = 30.0) -> int:
    """Run `cmds` as the pipeline `name` from stage `first`; 0 when all pass, else the failing stage's code."""
    out.mkdir(parents=True, exist_ok=True)
    st = Status(name, cmds, out)
    if first > 1 and (out / "status.json").exists():  # (a resume keeps what the earlier stages recorded)
        old = json.loads((out / "status.json").read_text())
        for s, o in zip(st.data["stages"][: first - 1], old["stages"]):
            s.update({k: v for k, v in o.items() if k not in ("n", "cmd", "log")})
    st.save()
    for s in st.data["stages"][first - 1:]:
        t0 = time.time()
        rc = run_stage(st, s, out, tick, stall_min * 60)
        s.update(rc=rc, ended=_now(), elapsed_s=round(time.time() - t0, 1))
        if s["state"] == "running":
            s["state"] = "done" if rc == 0 else "failed"
        print(f"[{name}] {s['n']}/{len(cmds)} {s['cmd']}: {s['state']} rc={rc} in {s['elapsed_s']:.0f}s  ({s['log']})", flush=True)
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
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("verb", choices=("run", "status", "list"))
    ap.add_argument("name", nargs="?")
    ap.add_argument("--from", dest="first", type=int, default=1)
    ap.add_argument("--stall", type=float, default=30.0, help="minutes without log growth and CPU before a stage is killed")
    ap.add_argument("--tick", type=float, default=30.0, help="seconds between heartbeats")
    a = ap.parse_args(argv)
    if a.verb == "list":
        for n, c in PIPELINES.items():
            print(f"{n}: {len(c)} stages")
        return 0
    if a.name not in PIPELINES:
        ap.error(f"name one of {', '.join(PIPELINES)}")
    out = OUT / a.name
    if a.verb == "status":
        return show(a.name, out)
    return run(a.name, PIPELINES[a.name], out, a.first, a.tick, a.stall)


if __name__ == "__main__":
    sys.exit(main())
