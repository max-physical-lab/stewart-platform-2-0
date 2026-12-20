"""Calibration jobs, and the camd requests that are calibration's (the lens record): a fit or a step that runs as its own process, so the hub never does its numbers (the numbers are the scripts').

`Job(argv, log)` starts `argv` in its own session (start_new_session: a Stop of the hub does not reach it), its stdout and stderr to `log`,
and reads its progress from the lines `PROGRESS <stage> <fraction>`. One job at a time: `start` refuses while one runs (a second one is the
page's refusal, not a queue). The job needs no lease once started. `wait_job` is the page's view: the state and the last progress.
`stop` kills the job's session; a job always ends in a final state (done, failed, or stopped), whatever its output holds.
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time
import sys
from collections import deque
from pathlib import Path

from host.calrun import camdctl
from host.cal.calstore import CalStore
from core import paths
from core.proc import kill_group
from host.contract.calrows import LENS_SECONDS, LENS_SECONDS_DEFAULT

PROGRESS = re.compile(r"^PROGRESS (\S+) ([0-9.]+)\s*$")


TAIL = 4  # the output's last lines a failed job's state says (what it printed last)
TAIL_CHARS = 300


class LensRecord:
    """calrun.lens.record: camd records a lens run for `seconds` (camd's own clock: its recording ends then). The hub says how far it has run
    (measured wall time) and that it is over; one at a time (a second is refused); Stop asks camd to stop (its frames so far are kept)."""

    def __init__(self):
        self.name: str | None = None
        self.seconds, self.t0, self.ended = 0, 0.0, ""  # ended: "stopped" once Stop came

    def state(self) -> str:
        if self.name is None:
            return "idle"
        if self.ended:
            return self.ended
        return "running" if time.monotonic() - self.t0 < self.seconds else "done"

    def view(self) -> dict:
        elapsed = 0.0 if self.name is None else time.monotonic() - self.t0
        return {
            "jid": f"lens-{self.name}",
            "state": self.state(),
            "stage": "recording",
            "fraction": min(1.0, elapsed / self.seconds) if self.seconds else 0.0,
            "log": "",
            "determinate": True,
        }


LENS = LensRecord()


def camd(action: str, **kw) -> dict:
    """camd's answer (camdctl.camd_control, #1212), or a refusal naming camd (not a raw connection error)."""
    try:
        return camdctl.camd_control(action, **kw)
    except OSError as e:
        raise ValueError(f"camd is not answering: {e}") from None


def lens_record(msg: dict) -> dict:
    """calrun.lens.record: camd records a lens run (mode lens) for the operator's hand-held board; no machine moves. Refused (ValueError)
    before camd is asked: a name that is not a string of the record's kind (a missing or null name is no name), a length out of range, a
    lens run under way."""
    name = msg.get("name")
    if not isinstance(name, str) or not paths.RECORD_NAME.match(name):
        raise ValueError(f"calrun.lens.record: name {name!r}: letters, digits, _ - . (at most 64)")
    seconds = int(msg.get("seconds", LENS_SECONDS_DEFAULT))
    if not LENS_SECONDS[0] <= seconds <= LENS_SECONDS[1]:
        raise ValueError(f"calrun.lens.record: seconds {LENS_SECONDS[0]}..{LENS_SECONDS[1]}")
    if LENS.state() == "running":
        raise ValueError(f"calrun.lens.record: lens record {LENS.name} is under way: wait for it, or stop it")
    _no_job_under_way("calrun.lens.record")
    got = camd("record", name=name, mode="lens", seconds=seconds)
    if not got.get("ok"):
        raise ValueError(f"camd: {got.get('msg', 'refused')}")
    LENS.name = name
    LENS.seconds = seconds
    LENS.t0 = time.monotonic()
    LENS.ended = ""
    return {"name": name, "seconds": seconds, "msg": got.get("msg", "")}


class Job:
    def __init__(
        self,
        jid: str,
        argv: list[str],
        log: Path,
        cwd: Path | None = None,
        determinate: bool = True,
        *,
        done_stage: str = "",
    ):
        self.jid = jid
        self.argv = argv
        self.log = log
        self.cwd = cwd
        self.state = "idle"
        self.stage, self.fraction = "", 0.0
        self.done_stage = done_stage
        self.determinate = (
            determinate  # its PROGRESS fractions are measured; False: it prints none (the page says indeterminate)
        )
        self.tail: deque[str] = deque(
            maxlen=TAIL
        )  # its last output lines (not PROGRESS): a failure says what it printed last
        self.proc: subprocess.Popen | None = None
        self.started = 0.0
        self.stopped = False
        self.rev_before: int | None = (
            None  # the calibration file's rev when the job started (what a Stop reports as written)
        )
        self._lock = threading.Lock()  # the reader's final state and Stop's decision are one at a time

    def _failed(self, why: str) -> str:
        said = " | ".join(x for x in self.tail if x)[-TAIL_CHARS:]
        return f"{why}: {said}" if said else why

    def start(self) -> None:
        self.log.parent.mkdir(parents=True, exist_ok=True)
        f = self.log.open("w")
        # the job's calibration writes are the hub's (CalStore._refuse_if_held: the note's pid is this hub, when it claimed the port); lane.sh
        # passes the environment on (exec env ... "$@")
        env = {**os.environ, "SP2_CAL_HUB": str(os.getpid())}
        self.proc = subprocess.Popen(
            self.argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            text=True,
            errors="replace",
            cwd=self.cwd,
            env=env,
        )  # (a non-UTF-8 byte is a U+FFFD, not a dead reader)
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
                elif line.strip():
                    self.tail.append(line.strip())
        except Exception as e:  # noqa: BLE001 a reader that dies must not leave the job "running": its session goes, the state says why
            error = e
            kill_group(self.proc.pid, self.proc)
        finally:
            code = self.proc.wait()
            f.close()
            with self._lock:
                if self.stopped:
                    self.state = "stopped"
                elif error is not None:
                    self.state = self._failed(f"failed (reader: {type(error).__name__}: {error})")
                else:
                    if code == 0 and self.done_stage:
                        self.stage = self.done_stage
                    self.state = "done" if code == 0 else self._failed(f"failed ({code})")

    def stop(self) -> dict | None:
        """Kill the job's session (SIGTERM, then SIGKILL): its reader ends it as `stopped` once the child is reaped. A child that has already
        exited on its own keeps the state it ended in (a Stop after the end is no Stop of this job). -> the report for the page (stop_report:
        which job, at what stage, what the calibration file took), or None: no job was stopped."""
        with self._lock:
            if (
                self.stopped or self.proc is None or self.state != "running" or self.proc.poll() is not None
            ):  # (a second Stop: already reported)
                return None
            self.stopped = True
        kill_group(self.proc.pid)  # (the reader thread reaps the leader)
        now = _rev()
        written = now is not None and now != self.rev_before
        wrote = (
            f"the calibration file took rev {self.rev_before} -> {now}"
            if written
            else "nothing was written to the calibration file"
        )
        at = f"at {self.stage} {self.fraction:.0%}" if self.stage else "before its first stage"
        text = f"calibration job {self.jid} ({' '.join(self.argv[-2:])}) stopped {at}: {wrote}"
        return stop_report(self.jid, self.stage, self.fraction, written, self.rev_before, now, text)

    def view(self) -> dict:
        return {
            "jid": self.jid,
            "state": self.state,
            "stage": self.stage,
            "fraction": self.fraction,
            "log": str(self.log),
            "determinate": self.determinate,
        }


class Jobs:
    """The hub's jobs: at most one running."""

    def __init__(self):
        self.current: Job | None = None
        self._n = 0

    def start(
        self, argv: list[str], log_dir: Path, cwd: Path | None = None, determinate: bool = True, *, done_stage: str = ""
    ) -> Job:
        if self.current is not None and self.current.state == "running":
            raise ValueError(f"a calibration job is under way ({self.current.jid}): wait for it")
        self._n += 1
        job = Job(f"cal-{self._n}", argv, log_dir / f"cal-{self._n}.log", cwd, determinate, done_stage=done_stage)
        job.start()
        self.current = job
        return job

    def stop(self) -> dict | None:
        """Stop the current job, if one runs (the hub's stop: the job's session, not the hub's). -> its report, or None."""
        return None if self.current is None else self.current.stop()


def _no_lens_under_way(who: str) -> None:
    if LENS.state() == "running":
        raise ValueError(f"{who}: lens record {LENS.name} is under way: wait for it, or stop it")


def _no_job_under_way(who: str) -> None:
    """A lens record and a calibration job are never both under way (one Stop must stop what runs): the one refuses while the other runs."""
    job = JOBS.current
    if job is not None and job.state == "running":
        raise ValueError(f"{who}: calibration job {job.jid} is under way: wait for it, or stop it")


def _stop_running() -> dict | None:
    """Stops what runs: the lens record (camd's /stop, its frames kept), else the calibration job (its session killed). -> its report, or None."""
    if LENS.state() == "running":
        camd("stop")
        LENS.ended = "stopped"
        return stop_report(
            f"lens-{LENS.name}",
            "recording",
            None,
            False,
            None,
            None,
            f"lens record {LENS.name} stopped (its frames kept); the calibration file was not written",
        )
    return JOBS.stop()


def stop() -> tuple[dict | None, dict | None]:
    """calrun.job.stop: stops the lens record under way or the calibration job. -> (the job's view as it is now (None: no job), the report of
    what was stopped (None: nothing ran)). The caller sends the report (host/served/realend.py send_job_stopped): one sender for every Stop."""
    lens = LENS.state() == "running"
    report = _stop_running()
    return (LENS.view() if lens else job_view()), report


def stop_report(
    jid: str,
    stage: str,
    fraction: float | None,
    written: bool,
    rev_before: int | None,
    rev_after: int | None,
    text: str,
) -> dict:
    """What a Stop reports (round 18 #213; the page's line is built from these fields, not from the text): the job, its stage (None before
    the first), the calibration file's rev before and after, whether it was written, and the words for the log."""
    return {
        "job": jid,
        "stage": stage or None,
        "fraction": fraction,
        "written": written,
        "rev_before": rev_before,
        "rev_after": rev_after,
        "text": text,
    }


def cancel_report() -> dict | None:
    """A Stop's cancel (round 17 #206, round 18 #213): stops the work under way (a Stop that is not the job.stop verb: an E-stop cancels it)
    -> the report of what was stopped, or None: nothing was running. A job the verb stopped already has nothing running here."""
    return _stop_running()


def _rev() -> int | None:
    """The calibration file's rev now (None: no file, or it cannot be read: the report says what it can)."""
    try:
        return CalStore().rev()
    except Exception:  # noqa: BLE001 (a report never fails the Stop; the rev is then said unknown by the caller)
        return None


# ---- the fit (calrun.fit): the scripts' own numbers, under lane.sh; the hub only starts them and reads their progress ----
ROOT = Path(__file__).resolve().parents[2]
# boardcal's lens and selfcal, skipwatch's baseline (the geometric identification is retired: geometry frozen at rev 2009), stickerfit's
# stickers (where the plate's stickers are, from recordings with the board on: host/cal/stickerfit.py; --write, its CLI's default is a dry run)
FIT_STEPS = ("lens", "selfcal", "baseline", "stickers")
FIT_ARGS = {
    "lens": ("host.calrun.boardcal", "lens"),
    "selfcal": ("host.calrun.boardcal", "selfcal"),
    "baseline": ("host.calrun.skipwatch", "baseline"),
    "stickers": ("host.cal.stickerfit", "--write"),
}
FIT_GB = 4.0  # GB the fit lane is given (lane.sh -m; a measured value should replace this one)
STICKERS_SAVED = "Sticker map saved. Start a new hub session and verify the applied revision before removing the board."
PROGRESS_FITS = (
    "selfcal",
    "baseline",
)  # the fits that print PROGRESS (lens is one solve: its progress is indeterminate)
JOBS = Jobs()


def fit_argv(step: str, dirs: list[str]) -> list[str]:
    """The command of a fit: lane.sh (one slot, FIT_GB), the module's entry point and its arguments (FIT_ARGS), then the recording directories."""
    if step not in FIT_STEPS:
        raise ValueError(f"calrun.fit: step {step!r}: one of {', '.join(FIT_STEPS)}")
    return ["sh", "tools/lane.sh", "-m", f"{FIT_GB:g}", "1", sys.executable, "-m", *FIT_ARGS[step], *dirs]


def fit(step: str, recs: str) -> dict:
    """calrun.fit: start the fit on the named recordings (slugs under the board directory). One job at a time (Jobs.start refuses)."""
    names = [r.strip() for r in recs.split(",") if r.strip()]
    if not names or not all(paths.RECORD_NAME.match(r) for r in names):
        raise ValueError("calrun.fit: recs: one or more recording names, comma-separated")
    _no_lens_under_way("calrun.fit")
    dirs = [str(paths.board_dir() / r) for r in names]
    job = JOBS.start(
        fit_argv(step, dirs),
        paths.logs_dir(),
        cwd=ROOT,
        determinate=step in PROGRESS_FITS,
        done_stage=STICKERS_SAVED if step == "stickers" else "",
    )
    job.rev_before = _rev()
    return job.view()


# ---- a bring-up step's analysis (calrun STEP.run): validate is the sim-vs-real fidelity gate; its verdict goes into the store ----
STEP_RUNS = ("validate",)  # the steps run as jobs (the catalog's enum): ident.validate's one command
STEP_GB = 4.0  # GB the validate lane is given (lane.sh -m): the sim's recording of the dossier's twin, as the fit lane


def step_argv(step: str, dossier: str) -> list[str]:
    """The command of a step's analysis: lane.sh (one slot, STEP_GB), ident.validate on the dossier, writing the store's validate section."""
    if step not in STEP_RUNS:
        raise ValueError(f"calrun.step.run: step {step!r}: one of {', '.join(STEP_RUNS)}")
    # The one deliberate host -> ident runtime edge: the analysis runs as its own process (a job), so lint sees no import for it.
    return [
        "sh",
        "tools/lane.sh",
        "-m",
        f"{STEP_GB:g}",
        "1",
        sys.executable,
        "-m",
        "ident.validate",
        "--real",
        dossier,
        "--out",
        str(paths.logs_dir() / "validate"),
        "--store",
        str(paths.calibration_path()),
    ]


def step_run(step: str, name: str) -> dict:
    """calrun STEP.run: the analysis of the named dossier (a slug under the board directory). One job at a time (Jobs.start refuses)."""
    if not paths.RECORD_NAME.match(name):
        raise ValueError("calrun.step.run: name: a dossier's name")
    _no_lens_under_way("calrun.step.run")
    job = JOBS.start(step_argv(step, str(paths.board_dir() / name)), paths.logs_dir(), cwd=ROOT, determinate=False)
    return job.view()


def job_view() -> dict | None:
    """cal.job: the current (or last) job's state and progress: what a page waits on (wait_job's `frame.cal.job`). A lens record is the
    job when it is the latest thing started."""
    job = None if JOBS.current is None else JOBS.current.view()
    if LENS.name is not None and (JOBS.current is None or LENS.t0 >= JOBS.current.started):
        return LENS.view()
    return job
