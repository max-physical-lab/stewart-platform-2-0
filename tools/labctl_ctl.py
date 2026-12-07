"""tools/labctl.py's control side. Each verb calls the owner of that fact and changes nothing itself: a lane job's hold is
`lane.sh --pause/--resume` (tools/lane-mem.sh), a detached run's cancel is `felix-job.sh cancel`, a queued request's place is its
ticket's name in the lane queue (tools/lane.sh orders by it), and a move withdraws the ticket and resubmits through tools/run.sh."""

from __future__ import annotations

import shlex
import time

from labctl_hosts import MacHost, ancestors, descendants, felix_job, lane, parse_report, ps_table

LANE_DIR = "${SP2_LANE_DIR:-/tmp/sp2-lane-gb}"
# The admit lock: lane.sh's one critical section for the queue's tickets (its admission, and the renames and withdrawals here). The same
# flock(2) as lane.sh admit_lock (perl on fd 7); held until the script that takes it exits. Expects $d = the lane dir.
START_WINDOW_S = 30  # how long move waits for the other Mac's run.sh to refuse the resubmission (a refusal comes back at once, before any queue wait)
ADMIT_LOCK_SH = (
    'exec 7>"$d/admit.lock" && perl -e \'open F, "<&=7"; use Fcntl ":flock"; alarm 5; exit(flock(F, LOCK_EX) ? 0 : 1)\' '
    '|| { echo "admit lock busy" >&2; exit 3; }'
)


def find(machines: list[MacHost], state: dict, ident: str) -> tuple[MacHost | None, dict | None]:
    """The job with this id on any Mac, and its Mac."""
    for h in machines:
        for j in state.get(h.name, {}).get("jobs", []):
            if j["id"] == ident:
                return h, j
    return None, None


def lane_pid_of(h: MacHost, job: dict) -> int | None:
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


def lane_jobs(h: MacHost) -> list[dict]:
    _, text, _ = lane(h, "--report")
    return parse_report(text)["jobs"]


def pause(h: MacHost, job: dict, resume: bool = False) -> dict:
    pid = lane_pid_of(h, job)
    if pid is None:
        return {"ok": False, "why": "not in a lane job on that Mac: nothing to hold"}
    rc, out, err = lane(h, f"--{'resume' if resume else 'pause'} {pid}")
    return {"ok": rc == 0, "lane_pid": pid, "out": out.strip(), "why": err.strip()[-300:] if rc else ""}


def cancel(h: MacHost, job: dict) -> dict:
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


def prio(h: MacHost, job: dict) -> dict:
    """Moves a queued request to the front: its ticket is renamed to key 0 (tools/lane.sh orders by the key), atomically; the waiter
    follows its ticket by pid each round."""
    if job["state"] != "queued":
        return {"ok": False, "why": f"{job['state']}, not queued: only a waiting request moves"}
    ticket = job["ticket"]
    slots = ticket.rsplit("-", 1)[1]
    new = f"0-{job['pid']}-{slots}"
    rc, out, err = h.sh(
        f'd="{LANE_DIR}"; {ADMIT_LOCK_SH}; q="$d/queue"; [ -e "$q/{ticket}" ] && [ ! -e "$q/{new}" ] && mv "$q/{ticket}" "$q/{new}" && echo moved'
    )
    ok = rc == 0 and "moved" in out
    return {"ok": ok, "ticket": new, "why": "" if ok else "ticket gone or taken: " + err.strip()[-200:]}


def withdraw(h: MacHost, job: dict) -> dict:
    """Under the admit lock: a request still queued (its ticket present) is withdrawn: its waiter is TERMed and confirmed gone (a zombie
    counts as gone), then its ticket is removed. Admitted or gone meanwhile: refused, nothing touched. Only one critical section can
    admit, rename or withdraw a ticket, so the check and the stop cannot race an admission."""
    pid, slots = job["pid"], job["ticket"].rsplit("-", 1)[1]
    live = f'{{ s=$(ps -o stat= -p {pid} 2>/dev/null); [ -n "$s" ] && [ "${{s#Z}}" = "$s" ]; }}'
    rc, out, err = h.sh(
        f'd="{LANE_DIR}"; {ADMIT_LOCK_SH}; '
        f't=$(ls "$d/queue" 2>/dev/null | grep -- "-{pid}-{slots}$" | head -n 1); '
        '[ -n "$t" ] || { echo gone; exit 0; }; '
        f"kill -TERM {pid} 2>/dev/null; i=0; while {live} && [ $i -lt 75 ]; do sleep 0.2; i=$((i+1)); done; "
        f'{live} && {{ echo alive; exit 1; }}; rm -f "$d/queue/$t"; echo withdrawn'
    )
    if rc == 3:
        return {"ok": False, "why": "the admit lock is busy: nothing withdrawn, try again"}
    if out.strip() == "withdrawn":
        return {"ok": True}
    if out.strip() == "gone":
        return {"ok": False, "why": "admitted or gone meanwhile: not moved (a started job is not moved)"}
    return {"ok": False, "why": "the waiter did not stop: not moved, not resubmitted: " + (out + err).strip()[-200:]}


def move(h: MacHost, job: dict, to: str) -> dict:
    """Only a queued request (not started): read its ticket (the request lane.sh wrote: cwd, GB, processes, command words), check the
    other Mac's run.sh takes it (dry), withdraw it under the admit lock (withdraw), resubmit with SP2_PLACE there, detached."""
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
    w = withdraw(h, job)
    if not w["ok"]:
        return w
    # The resubmission runs in the background (a queued forced run waits for room there); its exit status is written to a file, so a refusal
    # (run.sh exits before the job began: SP2_PLACE forced, the other Mac refused it) is seen inside the start window instead of as a success.
    # The window is the only wall clock here: a job still running (or queued there) after it is accepted, and its log is the rest of the story.
    log = f"${{TMPDIR:-/tmp}}/labctl-move-{job['pid']}.log"
    rcf = log + ".rc"
    rc, out, err = h.sh(
        f"rm -f {rcf}; cd {shlex.quote(cwd)} && ( (SP2_PLACE={to} sh tools/run.sh {args}) </dev/null >{log} 2>&1; echo $? >{rcf}.tmp; mv {rcf}.tmp {rcf} ) "
        f"</dev/null >/dev/null 2>&1 & echo $!; i=0; while [ ! -s {rcf} ] && [ $i -lt {START_WINDOW_S * 2} ]; do sleep 0.5; i=$((i+1)); done; "
        f"cat {rcf} 2>/dev/null"
    )
    code = out.strip().splitlines()[-1] if out.strip() else ""
    pid = out.strip().splitlines()[0] if out.strip() else ""
    if rc != 0:
        return {"ok": False, "why": f"could not resubmit on {to} (ssh failed: {err.strip()[-200:]}); the request is withdrawn: labctl run {to} {args}"}
    if code.isdigit() and int(code) != 0:
        return {
            "ok": False,
            "moved_to": None,
            "why": f"{to} refused the resubmission (exit {code}, log {log}): the request is withdrawn; resubmit with: sh tools/run.sh {args}",
        }
    return {"ok": True, "moved_to": to, "pid": pid, "log": log, "started_at": int(time.time())}
