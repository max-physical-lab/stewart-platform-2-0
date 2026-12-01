"""Calibration jobs (06 P3.5b), and the camd requests that are calibration's (the lens record): a fit or a step that runs as its own process, so the hub never does its numbers (the numbers are the scripts').

`Job(argv, log)` starts `argv` in its own session (start_new_session: a Stop of the hub does not reach it), its stdout and stderr to `log`,
and reads its progress from the lines `PROGRESS <stage> <fraction>`. One job at a time: `start` refuses while one runs (a second one is the
page's refusal, not a queue). The job needs no lease once started (06 P3.5b). `wait_job` is the page's view: the state and the last progress.
`stop` kills the job's session; a job always ends in a final state (done, failed, or stopped), whatever its output holds.
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time
import sys
from pathlib import Path

from host.cal import boardrec
from core import paths
from core.proc import kill_group

PROGRESS = re.compile(r"^PROGRESS (\S+) ([0-9.]+)\s*$")

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
LENS_SECONDS = (1, 600)  # s: a hand-held lens recording's length (06 P3.5b; the catalog's 1..600, default 120)


def lens_record(msg: dict) -> dict:
    """calrun.lens.record: camd records a lens run (mode lens) for the operator's hand-held board; no machine moves."""
    name = str(msg.get("name", ""))
    if not NAME_RE.match(name):
        raise ValueError(f"calrun.lens.record: name {name!r}: letters, digits, _ - . (at most 64)")
    seconds = int(msg.get("seconds", 120))
    if not LENS_SECONDS[0] <= seconds <= LENS_SECONDS[1]:
        raise ValueError(f"calrun.lens.record: seconds {LENS_SECONDS[0]}..{LENS_SECONDS[1]}")
    got = boardrec.camd_post(f"/record?name={name}&mode=lens&seconds={seconds}")
    if not got.get("ok"):
        raise ValueError(f"camd: {got.get('msg', 'refused')}")
    return {"name": name, "seconds": seconds, "msg": got.get("msg", "")}


class Job:
    def __init__(self, jid: str, argv: list[str], log: Path, cwd: Path | None = None):
        self.jid, self.argv, self.log, self.cwd = jid, argv, log, cwd
        self.state = "idle"
        self.stage, self.fraction = "", 0.0
        self.proc: subprocess.Popen | None = None
        self.started = 0.0
        self.stopped = False

    def start(self) -> None:
        self.log.parent.mkdir(parents=True, exist_ok=True)
        f = self.log.open("w")
        # the job's calibration writes are the hub's (CalStore._refuse_if_held: the note's pid is this hub, when it claimed the port); lane.sh
        # passes the environment on (exec env ... "$@")
        env = {**os.environ, "SP2_CAL_HUB": str(os.getpid())}
        self.proc = subprocess.Popen(self.argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, text=True,
                                     errors="replace", cwd=self.cwd, env=env)  # (a non-UTF-8 byte is a U+FFFD, not a dead reader)
        self.state, self.started = "running", time.monotonic()
        threading.Thread(target=self._read, args=(f,), daemon=True, name=f"caljob-{self.jid}").start()

    def _read(self, f) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        error: Exception | None = None
        try:
            for line in self.proc.stdout:
                f.write(line)
                f.flush()
                if (m := PROGRESS.match(line)) is not None:
                    self.stage, self.fraction = m.group(1), float(m.group(2))
        except Exception as e:  # a reader that dies must not leave the job "running": its session goes, the state says why
            error = e
            kill_group(self.proc.pid, self.proc)
        finally:
            code = self.proc.wait()
            f.close()
            if self.stopped:
                self.state = "stopped"
            elif error is not None:
                self.state = f"failed (reader: {type(error).__name__}: {error})"
            else:
                self.state = "done" if code == 0 else f"failed ({code})"

    def stop(self) -> None:
        """Kill the job's session (SIGTERM, then SIGKILL): its reader ends it as `stopped` once the child is reaped."""
        if self.proc is None or self.state != "running":
            return
        self.stopped = True
        kill_group(self.proc.pid)  # (the reader thread reaps the leader)

    def view(self) -> dict:
        return {"jid": self.jid, "state": self.state, "stage": self.stage, "fraction": self.fraction, "log": str(self.log)}


class Jobs:
    """The hub's jobs: at most one running."""

    def __init__(self):
        self.current: Job | None = None
        self._n = 0

    def start(self, argv: list[str], log_dir: Path, cwd: Path | None = None) -> Job:
        if self.current is not None and self.current.state == "running":
            raise ValueError(f"a calibration job is under way ({self.current.jid}): wait for it")
        self._n += 1
        job = Job(f"cal-{self._n}", argv, log_dir / f"cal-{self._n}.log", cwd)
        job.start()
        self.current = job
        return job

    def stop(self) -> None:
        """Stop the current job, if one runs (the hub's stop: the job's session, not the hub's)."""
        if self.current is not None:
            self.current.stop()


# ---- the fit (calrun.fit, 06 P3.5b): the scripts' own numbers, under lane.sh; the hub only starts them and reads their progress ----
ROOT = Path(__file__).resolve().parents[2]
FIT_STEPS = ("lens", "selfcal", "baseline", "geom")  # boardcal's lens and selfcal, skipwatch's baseline, the geometric identification
FIT_MODULE = {"lens": "host.cal.boardcal", "selfcal": "host.cal.boardcal", "baseline": "host.cal.skipwatch", "geom": "host.cal.geomfit"}
FIT_GB = 4.0  # GB the fit lane is given (lane.sh -m; the P3.10 measurement replaces this number)
_JOBS = Jobs()


def fit_argv(step: str, dirs: list[str]) -> list[str]:
    """The command of a fit: lane.sh (one slot, FIT_GB), the module's entry point, the step, then the recording directories."""
    if step not in FIT_STEPS:
        raise ValueError(f"calrun.fit: step {step!r}: one of {', '.join(FIT_STEPS)}")
    return ["sh", "tools/lane.sh", "1", "-m", f"{FIT_GB:g}", sys.executable, "-m", FIT_MODULE[step], step, *dirs]


def fit(step: str, recs: str) -> dict:
    """calrun.fit: start the fit on the named recordings (slugs under the board directory). One job at a time (Jobs.start refuses)."""
    names = [r.strip() for r in recs.split(",") if r.strip()]
    if not names or not all(NAME_RE.match(r) for r in names):
        raise ValueError("calrun.fit: recs: one or more recording names, comma-separated")
    base = paths.board_dir() / "geom" if step == "geom" else paths.board_dir()  # (geom: host/cal/geomrec.py's records)
    dirs = [str(base / r) for r in names]
    job = _JOBS.start(fit_argv(step, dirs), paths.logs_dir(), cwd=ROOT)
    return job.view()


# ---- a bring-up step's analysis (calrun.step.run, 13 A8): validate is the sim-vs-real fidelity gate; its verdict goes into the store ----
STEP_RUNS = ("validate",)  # the steps run as jobs (the catalog's enum): ident.validate's one command
STEP_GB = 4.0  # GB the validate lane is given (lane.sh -m): the sim's recording of the dossier's twin, as the fit lane


def step_argv(step: str, dossier: str) -> list[str]:
    """The command of a step's analysis: lane.sh (one slot, STEP_GB), ident.validate on the dossier, writing the store's validate section."""
    if step not in STEP_RUNS:
        raise ValueError(f"calrun.step.run: step {step!r}: one of {', '.join(STEP_RUNS)}")
    # The one deliberate host -> ident runtime edge: the analysis runs as its own process (a job), so lint sees no import for it.
    return ["sh", "tools/lane.sh", "1", "-m", f"{STEP_GB:g}", sys.executable, "-m", "ident.validate", "--real", dossier,
            "--out", str(paths.logs_dir() / "validate"), "--store", str(paths.calibration_path())]


def step_run(step: str, name: str) -> dict:
    """calrun.step.run: the analysis of the named dossier (a slug under the board directory). One job at a time (Jobs.start refuses)."""
    if not NAME_RE.match(name):
        raise ValueError("calrun.step.run: name: a dossier's name")
    job = _JOBS.start(step_argv(step, str(paths.board_dir() / name)), paths.logs_dir(), cwd=ROOT)
    return job.view()


def job_view() -> dict | None:
    """cal.job: the current (or last) job's state and progress: what a page waits on (wait_job's `frame.cal.job`)."""
    return None if _JOBS.current is None else _JOBS.current.view()

