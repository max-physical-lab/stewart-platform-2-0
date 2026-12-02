"""tools/labctl.py's control side. Each verb calls the owner of that fact and changes nothing itself: a lane job's hold is
`lane.sh --pause/--resume` (tools/lane-mem.sh), a detached run's cancel is `felix-job.sh cancel`, a queued request's place is its
ticket's name in the lane queue (tools/lane.sh orders by it), and a move withdraws the ticket and resubmits through tools/run.sh."""

from __future__ import annotations

import shlex
import time

from labctl_hosts import Host, ancestors, descendants, felix_job, lane, parse_report, ps_table

LANE_DIR = "${SP2_LANE_DIR:-/tmp/sp2-lane-gb}"


def find(machines: list[Host], state: dict, ident: str) -> tuple[Host | None, dict | None]:
    """The job with this id on any Mac, and its Mac."""
    for h in machines:
        for j in state.get(h.name, {}).get("jobs", []):
            if j["id"] == ident:
                return h, j
    return None, None


def lane_pid_of(h: Host, job: dict) -> int | None:
    """The lane job (lane.sh pid) a job runs in: the job itself, or its nearest registered ancestor (a stage's runner, a run's session)."""
    if job["kind"] == "lane":
        return job["pid"]
    lanes = {j["pid"] for j in lane_jobs(h)}
    if job["kind"] == "stage":
        root = job.get("pid")
    else:  # run: the session leader (perl's pid) is the pgid the record holds
        _, out, _ = h.sh(f'cat "$HOME/sp2-state/runs/{job["id"]}/pgid" 2>/dev/null')
        root = int(out.strip()) if out.strip().isdigit() else None
    if root is None:
        return None
    table = ps_table(h)
    hit = sorted(p for p in lanes if p == root or root in ancestors(table, p))
    return hit[0] if hit else None


def lane_jobs(h: Host) -> list[dict]:
    _, text, _ = lane(h, "--report")
    return parse_report(text)["jobs"]


def pause(h: Host, job: dict, resume: bool = False) -> dict:
    pid = lane_pid_of(h, job)
    if pid is None:
        return {"ok": False, "why": "not in a lane job on that Mac: nothing to hold"}
    rc, out, err = lane(h, f"--{'resume' if resume else 'pause'} {pid}")
    return {"ok": rc == 0, "lane_pid": pid, "out": out.strip(), "why": err.strip()[-300:] if rc else ""}


def cancel(h: Host, job: dict) -> dict:
    """run: felix-job.sh cancel (its group, rc 143). stage: the runner and its tree (TERM). lane: the tree (TERM); queued: the waiter
    (its EXIT trap removes the ticket)."""
    if job["kind"] == "run":
        rc, _, err = felix_job(h, f"cancel {shlex.quote(job['id'])} 15")
        return {"ok": rc == 0, "why": err.strip()[-300:] if rc else ""}
    root = job.get("pid")
    if root is None:
        return {"ok": False, "why": "no process to cancel"}
    pids = [root] + descendants(ps_table(h), root)
    h.sh("kill -TERM " + " ".join(str(p) for p in pids) + " 2>/dev/null; true")
    return {"ok": True, "signalled": pids}


def prio(h: Host, job: dict) -> dict:
    """Moves a queued request to the front: its ticket is renamed to key 0 (tools/lane.sh orders by the key), atomically; the waiter
    follows its ticket by pid each round."""
    if job["state"] != "queued":
        return {"ok": False, "why": f"{job['state']}, not queued: only a waiting request moves"}
    ticket = job["ticket"]
    slots = ticket.rsplit("-", 1)[1]
    new = f"0-{job['pid']}-{slots}"
    rc, out, err = h.sh(f'd="{LANE_DIR}/queue" && [ -e "$d/{ticket}" ] && [ ! -e "$d/{new}" ] && mv "$d/{ticket}" "$d/{new}" && echo moved')
    ok = rc == 0 and "moved" in out
    return {"ok": ok, "ticket": new, "why": "" if ok else "ticket gone or taken: " + err.strip()[-200:]}


def move(h: Host, job: dict, to: str) -> dict:
    """Only a queued request (not started): read its ticket (the request lane.sh wrote: cwd, GB, processes, command words), check the
    other Mac's run.sh takes it (dry), withdraw the ticket (TERM the waiter), resubmit with SP2_PLACE there, detached."""
    if job["kind"] != "lane" or job["state"] != "queued":
        return {"ok": False, "why": f"{job['state']}: only a queued lane request can move (a started job is not moved)"}
    if to == h.name or to not in ("felix", "oscar"):
        return {"ok": False, "why": "target must be the other Mac (felix or oscar)"}
    ticket = job["ticket"]
    _, body, _ = h.sh(f'cat "{LANE_DIR}/queue/{ticket}" 2>/dev/null')
    req = body.splitlines()
    if len(req) < 3:
        return {"ok": False, "why": "the ticket records no request (written by an older lane.sh)"}
    cwd, gb, procs, words = req[0], req[1], req[2], req[3:]
    args = " ".join(shlex.quote(w) for w in ["-m", gb, procs, *words])
    rc, out, err = h.sh(f"cd {shlex.quote(cwd)} && SP2_PLACE={to} sh tools/run.sh --dry {args}")
    if rc != 0 or "place:" not in out:
        return {"ok": False, "why": f"{to} cannot take it: {(err or out).strip()[-300:]}"}
    h.sh(f'kill -TERM {job["pid"]} 2>/dev/null; i=0; while [ -e "{LANE_DIR}/queue/{ticket}" ] && [ $i -lt 50 ]; do sleep 0.2; i=$((i+1)); done')
    log = f"${{TMPDIR:-/tmp}}/labctl-move-{job['pid']}.log"
    rc, out, err = h.sh(f"cd {shlex.quote(cwd)} && (SP2_PLACE={to} exec sh tools/run.sh {args}) </dev/null >{log} 2>&1 & echo $!")
    return {"ok": rc == 0, "moved_to": to, "pid": out.strip(), "log": log, "started_at": int(time.time()),
            "why": err.strip()[-200:] if rc else ""}
