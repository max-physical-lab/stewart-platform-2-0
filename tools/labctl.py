#!/usr/bin/env python3
"""The lab's compute from one command (for the organizing agent): see and control the jobs on this Mac and the other one (oscar, felix).
Reads and controls go through their owners (tools/lane.sh, tools/stages.py, tools/felix-job.sh, tools/run.sh); placement stays
tools/run.sh, this is the hand-run front door. JSON on stdout when not a terminal (or --json); a short table on a terminal.

  uv run python tools/labctl.py status [--json]          each Mac: RAM, load, lane slots, queue, running lane jobs (unreachable: why)
  uv run python tools/labctl.py jobs [--json]            every job: lane, pipeline stage, detached run; id, machine, state, stage, last line
  uv run python tools/labctl.py log <id> [--tail N] [--follow]
  uv run python tools/labctl.py run --on felix|oscar|local [-m GB] <n> <cmd…>     = SP2_PLACE=… sh tools/run.sh
  uv run python tools/labctl.py pause|resume <id>        SIGSTOP/SIGCONT the job's lane tree; a manual pause is held (the watchdog leaves it)
  uv run python tools/labctl.py cancel <id>              the owner's cancel: felix-job.sh cancel, the stage runner's tree, the lane tree or a waiter
  uv run python tools/labctl.py prio <id>                a queued request to the front of the lane queue
  uv run python tools/labctl.py move <id> felix|oscar    a queued (not started) request: withdraw and resubmit there
  uv run python tools/labctl.py rerun <id>               a detached run the reboot lost ("lost (rerunnable)"): start it again from its beginning
  uv run python tools/labctl.py cloud status|submit|log|fetch|cancel|capacity [args…]   = tools/cloud.py (AWS Batch Spot, scale-to-zero)
Ids: lane jobs `lane:<machine>:<pid>`; pipeline stages and detached runs carry their record's id (jobs lists them)."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys

import labctl_ctl as ctl
from labctl_hosts import ROOT, MacHost, collect, hosts


def emit(obj, as_json: bool, table: list[str] | None = None) -> None:
    if as_json or not sys.stdout.isatty() or table is None:
        print(json.dumps(obj, indent=1, ensure_ascii=False))
    else:
        print("\n".join(table))


def status_table(state: dict) -> list[str]:
    out = []
    for name, f in state.items():
        if not f.get("reachable"):
            out.append(f"{name}: unreachable ({f.get('why')})")
            continue
        m, s = f["mem"], f["slots"]
        out.append(
            f"{name}: RAM {m.get('avail_gb')}/{m.get('total_gb')} GB free, swap {m.get('swap_mb')} MB, load {m.get('load')}, "
            f"slots {s.get('held')}/{s.get('total')} held"
        )
        for j in f["jobs"]:
            if j["kind"] == "lane":
                out.append(f"  {j['id']:<22} {j['state']:<8} {j['gb']} GB  {j['cmd'][:60]}")
        for q in f["queue"]:
            out.append(f"  queued {q['ticket']} prio {q['prio']} {q['slots']} slots age {q['age_s']} s")
    return out


def cmd_status(a) -> int:
    state = collect(hosts())
    emit(state, a.json, status_table(state))
    return 0


def jobs_table(rows: list[dict]) -> list[str]:
    return [
        f"{j['id']:<40} {j['machine']:<7} {j['kind']:<6} {j['state']:<8} {str(j.get('stage') or '-'):<6} "
        f"{(j.get('last_line') or j.get('cmd') or '')[:70]}" + (f"  OVER: unique {j['unique_gb']} GB > declared {j['gb']} GB" if j.get("over_declared") else "")
        for j in rows
    ]


def cmd_jobs(a) -> int:
    state = collect(hosts())
    rows = [j for f in state.values() for j in f.get("jobs", [])]
    errors = {n: f.get("why") or f.get("errors") for n, f in state.items() if not f.get("reachable") or f.get("errors")}
    emit({"jobs": rows, "errors": errors}, a.json, jobs_table(rows))
    return 0


def find_job(ident: str) -> tuple[MacHost, dict]:
    machines = hosts()
    state = collect(machines)
    h, job = ctl.find(machines, state, ident)
    if h is None or job is None:
        print(json.dumps({"ok": False, "why": f"no job {ident} on any Mac (labctl jobs lists them)"}), file=sys.stderr)
        sys.exit(1)
    return h, job


def cmd_log(a) -> int:
    h, job = find_job(a.id)
    if job["kind"] == "lane":
        print(json.dumps({"ok": False, "why": "a lane job has no log of its own: its stage or run record names one"}), file=sys.stderr)
        return 1
    path = job["log"]
    # a $HOME path expands on the Mac (a double-quoted $HOME), the rest is one shell word: no quoting of the path can break the command
    word = f'"$HOME"{shlex.quote(path[len("$HOME") :])}' if path.startswith("$HOME") else shlex.quote(path)
    if a.follow:
        script = f"tail -n {int(a.tail)} -f {word}"
        if h.target is None:
            return subprocess.call(["sh", "-c", script])
        return subprocess.call(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4", h.target, "sh -c " + shlex.quote(script)])
    rc, out, err = h.sh(f"tail -n {int(a.tail)} {word}")
    print(out, end="")
    if rc:
        print(err, file=sys.stderr)
    return rc


def cmd_rerun(a) -> int:
    """A detached run the machine lost (no rc, no live group): tools/felix-run.sh --rerun, which starts it again from its beginning."""
    h, job = find_job(a.id)
    if job["kind"] != "run" or not job.get("rerunnable"):
        print(json.dumps({"ok": False, "why": f"{job['kind']} {job['state']}: only a lost detached run reruns (labctl jobs shows it)"}), file=sys.stderr)
        return 1
    # cwd = this checkout: felix-run.sh reads the commit from the git repo it runs in (the caller's cwd may be no checkout at all)
    return subprocess.call(["sh", str(ROOT / "tools" / "felix-run.sh"), "--rerun", a.id], cwd=ROOT, env={**os.environ, "SP2_REMOTE": h.name})


def cmd_run(a) -> int:
    env = {**os.environ, "SP2_PLACE": a.on}
    argv = ["sh", str(ROOT / "tools" / "run.sh")] + (["-m", a.m] if a.m else []) + [str(a.n)] + a.cmd
    os.execvpe("sh", argv, env)
    return 1


def cmd_cloud(a) -> int:
    return subprocess.call([sys.executable, str(ROOT / "tools" / "cloud.py"), *a.args])


def cmd_control(a) -> int:
    h, job = find_job(a.id)
    if a.verb == "pause":
        res = ctl.pause(h, job)
    elif a.verb == "resume":
        res = ctl.pause(h, job, resume=True)
    elif a.verb == "cancel":
        res = ctl.cancel(h, job)
    elif a.verb == "prio":
        res = ctl.prio(h, job)
    else:
        res = ctl.move(h, job, a.to)
    res.update(id=a.id, machine=h.name)
    print(json.dumps(res, indent=1, ensure_ascii=False))
    return 0 if res.get("ok") else 1


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="labctl", description=(__doc__ or "").split("\n")[0])
    sub = ap.add_subparsers(dest="verb", required=True)
    for name in ("status", "jobs"):
        sub.add_parser(name).add_argument("--json", action="store_true")
    lg = sub.add_parser("log")
    lg.add_argument("id")
    lg.add_argument("--tail", type=int, default=40)
    lg.add_argument("--follow", action="store_true")
    rn = sub.add_parser("run")
    rn.add_argument("--on", required=True, choices=["felix", "oscar", "local"])
    rn.add_argument("-m", default=None)
    rn.add_argument("n", type=int)
    rn.add_argument("cmd", nargs=argparse.REMAINDER)
    for name in ("pause", "resume", "cancel", "prio", "rerun"):
        sub.add_parser(name).add_argument("id")
    mv = sub.add_parser("move")
    mv.add_argument("id")
    mv.add_argument("to", choices=["felix", "oscar"])
    cl = sub.add_parser("cloud")
    cl.add_argument("args", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    if a.verb == "status":
        return cmd_status(a)
    if a.verb == "jobs":
        return cmd_jobs(a)
    if a.verb == "log":
        return cmd_log(a)
    if a.verb == "run":
        if not a.cmd:
            ap.error("run needs a command")
        return cmd_run(a)
    if a.verb == "cloud":
        return cmd_cloud(a)
    if a.verb == "rerun":
        return cmd_rerun(a)
    return cmd_control(a)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
