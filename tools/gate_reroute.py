"""X8: a cloud gate that has waited on the box's lane past WAIT_S, while felix has room for it, is rerouted to felix.

tools/test-changed.sh starts this in the background beside the cloud gate (tools/cloud-run.sh). It watches the gate's log: the box
prints `lane: waiting for …` while its job queues for slots and `job work-…` once it is detached. When the wait has lasted
SP2_REROUTE_AFTER seconds (default 600) and `tools/run.sh --dry` says felix fits the gate now ("place: felix … fits there now"),
it (1) stops the gate's local process, (2) finishes the box's job (`tools/cloud-job.sh finish <id>`: the job's processes and its
worktree go; the box itself is never stopped), (3) writes the reason to `<log>.rerouted`, which test-changed reads to run the files
on felix through tools/run.sh. The reroute and its reason are printed. Nothing else is changed.

    python tools/gate_reroute.py <log> <cloud pid> <processes> [-m GB] -- <pytest file …>

Env (tests): SP2_RUN_SH (default `sh tools/run.sh`), SP2_REROUTE_CANCEL (a command that takes the job id as its last argument),
SP2_REROUTE_AFTER, SP2_REROUTE_POLL (s).
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

WAIT_RE = re.compile(r"^lane: waiting for", re.M)
JOB_RE = re.compile(r"\bjob (work-\S+)")
FELIX_FITS = re.compile(r"^place: felix\b.*\bfits there now\b", re.M)
ROOT = Path(__file__).resolve().parent.parent


def waiting(text: str) -> bool:
    """The box's newest lane line says it is waiting for room (not that the job started)."""
    lines = [ln for ln in text.splitlines() if ln.startswith("lane: ")]
    return bool(lines) and bool(WAIT_RE.match(lines[-1]))


def job_id(text: str) -> str | None:
    m = JOB_RE.search(text)
    return m.group(1) if m else None


def decide(waited_s: float, fits: bool, after_s: float) -> bool:
    return fits and waited_s >= after_s


def felix_fits(procs: int, gb: str | None, files: list[str]) -> tuple[bool, str]:
    """tools/run.sh --dry: where the gate would run now; True only when felix takes it (it fits there now, not queued)."""
    run = shlex.split(os.environ.get("SP2_RUN_SH", "sh tools/run.sh"))
    cmd = [*run, "--dry", *(["-m", gb] if gb else []), str(procs), "uv", "run", "pytest", *files]
    out = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=120).stdout
    return bool(FELIX_FITS.search(out)), out.strip()


def cancel(job: str) -> None:
    """Finish the box's job; the box stays up (cloud-job.sh finish: its processes and worktree, nothing else)."""
    override = os.environ.get("SP2_REROUTE_CANCEL")
    if override:
        subprocess.run([*shlex.split(override), job], cwd=ROOT, check=False)
        return
    lane = Path(os.environ.get("SP2_CLOUD_STATE", Path.home() / ".cache" / "sp2-cloud")) / "lane"
    try:
        _, ip = lane.read_text().split()[:2]
    except (OSError, ValueError):
        print(f"gate_reroute: no lane box on record: job {job} is not finished on the box", file=sys.stderr)
        return
    script = f'. tools/cloud-lib.sh && tool=gate && ssh_ "ubuntu@{ip}" "sh -s -- finish {job}" < tools/cloud-job.sh'
    subprocess.run(["sh", "-c", script], cwd=ROOT, check=False)


def alive(pid: int) -> bool:
    """Running: a zombie (ended, not yet reaped by its parent) is not running."""
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


def watch(log: Path, pid: int, procs: int, gb: str | None, files: list[str]) -> str | None:
    """The reason when the gate was rerouted, None when the cloud gate ended without one."""
    after = float(os.environ.get("SP2_REROUTE_AFTER", 600))
    poll = float(os.environ.get("SP2_REROUTE_POLL", 30))
    since = None
    while alive(pid):
        text = log.read_text(errors="replace") if log.exists() else ""
        if waiting(text):
            since = since if since is not None else time.monotonic()
            waited = time.monotonic() - since
            if waited >= after:
                fits, detail = felix_fits(procs, gb, files)
                if decide(waited, fits, after):
                    job = job_id(text)
                    reason = f"the box queued the gate {waited:.0f} s for lane room; felix has room now ({detail})"
                    print(f"test:changed: rerouting the gate to felix: {reason}", file=sys.stderr, flush=True)
                    os.kill(pid, signal.SIGTERM)
                    if job:
                        cancel(job)
                    Path(f"{log}.rerouted").write_text(reason + "\n")
                    return reason
        else:
            since = None
        time.sleep(poll)
    return None


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("log", type=Path)
    ap.add_argument("pid", type=int)
    ap.add_argument("procs", type=int)
    ap.add_argument("-m", dest="gb", default=None)
    ap.add_argument("files", nargs="*")
    a = ap.parse_args(argv)
    watch(a.log, a.pid, a.procs, a.gb, a.files)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
