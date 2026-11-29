"""Calibration jobs (06 P3.5b), and the camd requests that are calibration's (the lens record): a fit or a step that runs as its own process, so the hub never does its numbers (the numbers are the scripts').

`Job(argv, log)` starts `argv` in its own session (start_new_session: a Stop of the hub does not reach it), its stdout and stderr to `log`,
and reads its progress from the lines `PROGRESS <stage> <fraction>`. One job at a time: `start` refuses while one runs (a second one is the
page's refusal, not a queue). The job needs no lease once started (06 P3.5b). `wait_job` is the page's view: the state and the last progress.
"""

from __future__ import annotations

import re
import subprocess
import threading
import time
from pathlib import Path

from host import boardrec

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
    def __init__(self, jid: str, argv: list[str], log: Path):
        self.jid, self.argv, self.log = jid, argv, log
        self.state = "idle"
        self.stage, self.fraction = "", 0.0
        self.proc: subprocess.Popen | None = None
        self.started = 0.0

    def start(self) -> None:
        self.log.parent.mkdir(parents=True, exist_ok=True)
        f = self.log.open("w")
        self.proc = subprocess.Popen(self.argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, text=True)
        self.state, self.started = "running", time.monotonic()
        threading.Thread(target=self._read, args=(f,), daemon=True, name=f"caljob-{self.jid}").start()

    def _read(self, f) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        for line in self.proc.stdout:
            f.write(line)
            f.flush()
            if (m := PROGRESS.match(line)) is not None:
                self.stage, self.fraction = m.group(1), float(m.group(2))
        code = self.proc.wait()
        f.close()
        self.state = "done" if code == 0 else f"failed ({code})"

    def view(self) -> dict:
        return {"jid": self.jid, "state": self.state, "stage": self.stage, "fraction": self.fraction, "log": str(self.log)}


class Jobs:
    """The hub's jobs: at most one running."""

    def __init__(self):
        self.current: Job | None = None
        self._n = 0

    def start(self, argv: list[str], log_dir: Path) -> Job:
        if self.current is not None and self.current.state == "running":
            raise ValueError(f"a calibration job is under way ({self.current.jid}): wait for it")
        self._n += 1
        job = Job(f"cal-{self._n}", argv, log_dir / f"cal-{self._n}.log")
        job.start()
        self.current = job
        return job
