"""tools/cloud-job.sh, the box's side of a detached job, run for real in a scratch HOME (no systemd: SP2_NO_SYSTEMD,
no bucket: SP2_BUCKET unset, a stub `uv` and lane): submit returns at once, the job runs on without the caller,
poll hands out the log from an offset with the status first, a job whose process vanished is reported lost."""

import os
import subprocess
import time
from pathlib import Path

JOB = Path(__file__).resolve().parent.parent / "tools" / "cloud-job.sh"


class Home:
    def __init__(self, tmp: Path):
        self.home = tmp / "home"
        (self.home / "jobs" / "j1").mkdir(parents=True)
        (self.home / ".local" / "bin").mkdir(parents=True)  # (the script puts ~/.local/bin ahead of /usr/local/bin: a real uv on the box must not win)
        (self.home / "job.sh").write_text(JOB.read_text())
        (self.home / "lane.sh").write_text('#!/bin/sh\nshift\n"$@"\n')  # lane.sh <p> <cmd…>: no slots here
        for name, body in (("uv", "exit 0"), ("nproc", "echo 4")):
            (self.home / ".local" / "bin" / name).write_text(f"#!/bin/sh\n{body}\n")
            (self.home / ".local" / "bin" / name).chmod(0o755)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")} | {
            "HOME": str(self.home), "PATH": os.environ['PATH'], "SP2_NO_SYSTEMD": "1"}

    def job(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["sh", str(self.home / "job.sh"), *args], env=self.env, cwd=self.home, capture_output=True, text=True, timeout=60)

    def wait_exit(self, job="j1", seconds=30) -> str:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            s = self.job("status", job).stdout.strip()
            if s.startswith("EXIT"):
                return s
            time.sleep(0.2)
        raise AssertionError("the job never ended")


def test_submit_returns_at_once_and_the_job_runs_on_without_the_caller(tmp_path):
    h = Home(tmp_path)
    t0 = time.monotonic()
    r = h.job("submit", "j1", "1", "echo started; sleep 2; echo finished; exit 3", "out/a.txt")
    assert r.stdout.strip() == "SUBMITTED" and time.monotonic() - t0 < 1.5, r.stderr  # (not 2 s: the job is detached)
    assert h.job("status", "j1").stdout.strip() == "RUNNING"
    assert (h.home / "jobs" / "j1.paths").read_text() == "out/a.txt\n"
    assert h.wait_exit() == "EXIT 3"
    log = (h.home / "jobs" / "j1.log").read_text()
    assert "started" in log and "finished" in log and "box:" in log


def test_poll_gives_the_log_from_an_offset_and_the_status_first(tmp_path):
    h = Home(tmp_path)
    h.job("submit", "j1", "1", "echo abcdef")
    h.wait_exit()
    full = (h.home / "jobs" / "j1.log").read_text()
    r = h.job("poll", "j1", "0")
    assert r.stdout == full and r.stderr.strip() == "@@STATUS EXIT 0"
    r = h.job("poll", "j1", str(len(full) - 4))
    assert r.stdout == full[-4:]


def test_a_job_whose_process_is_gone_without_an_exit_file_is_lost_not_running(tmp_path):
    h = Home(tmp_path)
    j = h.home / "jobs"
    (j / "j1.started").write_text("")
    (j / "j1.pid").write_text("999999")  # no such process
    assert h.job("status", "j1").stdout.strip() == "EXIT 137"
    assert h.job("status", "nojob").stdout.strip() == "NOTSTARTED"
