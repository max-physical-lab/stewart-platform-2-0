"""tools/cloud-idle.sh, the box's idle watchdog, against a fake /proc (SP2_PROC), a fake ssh count and a
shutdown command that touches a file. Time is shrunk: a tick is 1 s and a "minute" 2 s."""

import subprocess
import threading
from pathlib import Path

import pytest

IDLE = Path(__file__).resolve().parent.parent / "tools" / "cloud-idle.sh"


class FakeBox:
    def __init__(self, tmp: Path, *, ssh: int, busy_cpu: bool, job: bool, rx_per_s: int = 0, nojob_secs: int = 1000, unit: bool = False):
        self.tmp = tmp
        self.proc = tmp / "proc"
        (self.proc / "net").mkdir(parents=True)
        (tmp / "jobs").mkdir()
        (tmp / "min").write_text("1")
        (tmp / "ssh").write_text(str(ssh))
        self.idle = self.total = self.rx = 0
        self.busy, self.rx_per_s = busy_cpu, rx_per_s
        if job:  # a process whose cwd is under ~/jobs
            (self.proc / "123").mkdir()
            (self.proc / "123" / "cwd").symlink_to(tmp / "jobs" / "lane-x")
        (tmp / "units").write_text("sp2-job-lane-x.service loaded active running sp2 job\n" if unit else "")
        self.write()
        self.stop = threading.Event()
        threading.Thread(target=self.tick, daemon=True).start()
        self.env = {"PATH": "/usr/bin:/bin", "SP2_PROC": str(self.proc), "SP2_IDLE_MINFILE": str(tmp / "min"),
                    "SP2_IDLE_SSH": str(tmp / "ssh"), "SP2_IDLE_JOBS": str(tmp / "jobs"), "SP2_IDLE_TICK": "1",
                    "SP2_IDLE_MIN_SECS": "2", "SP2_IDLE_NOJOB_SECS": str(nojob_secs),
                    "SP2_IDLE_SHUTDOWN": f"touch {tmp / 'down'}", "SP2_IDLE_UNITS": f"cat {tmp / 'units'}"}

    def write(self):
        (self.proc / "stat").write_text(f"cpu  {self.total - self.idle} 0 0 {self.idle} 0 0 0 0\n")
        (self.proc / "net" / "dev").write_text(
            f"Inter-|   Receive\n face |bytes\n    lo: 999999999 1 0 0\n  eth0: {self.rx} 1 0 0\n")

    def tick(self):  # 100 jiffies a 0.25 s: all busy, or all idle
        while not self.stop.wait(0.25):
            self.total += 100
            self.idle += 0 if self.busy else 100
            self.rx += self.rx_per_s // 4
            self.write()

    def run(self, seconds: float) -> bool:
        """Run the watchdog for up to `seconds`; True when it shut the box down."""
        p = subprocess.Popen(["sh", str(IDLE)], env=self.env)
        try:
            p.wait(seconds)
        except subprocess.TimeoutExpired:
            p.kill()
        self.stop.set()
        return (self.tmp / "down").exists()


def test_no_ssh_session_is_idle(tmp_path):
    assert FakeBox(tmp_path, ssh=0, busy_cpu=True, job=False).run(8)


def test_ssh_open_but_nothing_happening_is_idle(tmp_path):
    """The 2026-10-20 case: an open (stalled) ssh, a quiet CPU, no job, no traffic."""
    assert FakeBox(tmp_path, ssh=3, busy_cpu=False, job=False).run(8)


@pytest.mark.parametrize(("busy_cpu", "job", "rx_per_s"), [(True, False, 0), (False, True, 0), (False, False, 5_000_000)],
                         ids=["cpu busy", "job running", "network busy"])
def test_ssh_open_and_any_activity_is_not_idle(tmp_path, busy_cpu, job, rx_per_s):
    assert not FakeBox(tmp_path, ssh=3, busy_cpu=busy_cpu, job=job, rx_per_s=rx_per_s).run(7)


def test_no_job_for_the_hard_limit_shuts_down_even_with_ssh_and_a_busy_cpu(tmp_path):
    assert FakeBox(tmp_path, ssh=3, busy_cpu=True, job=False, rx_per_s=5_000_000, nojob_secs=4).run(10)


def test_a_running_job_resets_the_no_job_clock(tmp_path):
    assert not FakeBox(tmp_path, ssh=3, busy_cpu=True, job=True, nojob_secs=3).run(7)


def test_a_running_job_unit_is_activity_even_with_no_ssh_and_a_quiet_cpu(tmp_path):
    """Jobs are detached (sp2-job-<id> systemd units): the caller may be gone, the job is still work."""
    assert not FakeBox(tmp_path, ssh=0, busy_cpu=False, job=False, unit=True).run(7)


def test_a_job_unit_resets_the_no_job_clock(tmp_path):
    assert not FakeBox(tmp_path, ssh=3, busy_cpu=True, job=False, unit=True, nojob_secs=3).run(7)


def test_a_job_that_ended_leaves_the_box_idle_after_the_wait(tmp_path):
    assert FakeBox(tmp_path, ssh=0, busy_cpu=False, job=False, unit=False).run(8)
