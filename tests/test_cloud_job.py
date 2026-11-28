"""tools/cloud-job.sh, the box's side of a detached job, run for real in a scratch HOME (no systemd: SP2_NO_SYSTEMD,
no bucket: SP2_BUCKET unset, a stub `uv` and lane): submit returns at once, the job runs on without the caller,
poll hands out the log from an offset with the status first, a job whose process vanished is reported lost."""

import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

JOB = Path(__file__).resolve().parent.parent / "tools" / "cloud-job.sh"


class Home:
    def __init__(self, tmp: Path):
        self.home = tmp / "home"
        (self.home / "jobs" / "j1").mkdir(parents=True)
        (self.home / ".local" / "bin").mkdir(parents=True)  # (the script puts ~/.local/bin ahead of /usr/local/bin: a real uv on the box must not win)
        (self.home / "job.sh").write_text(JOB.read_text())
        # lane.sh -m <GB> <p> <cmd…>: no slots here; what the box's lane is told is kept in lane.args
        (self.home / "lane.sh").write_text('#!/bin/sh\necho "$SP2_LANE_MEMGB $SP2_LANE_PRIO $1 $2 $3" > "$HOME/lane.args"\necho "${SP2_NO_STAGES:-}" > "$HOME/lane.nostages"\nshift 3\n"$@"\n')
        for name, body in (("uv", "exit 0"), ("nproc", "echo 4")):
            (self.home / ".local" / "bin" / name).write_text(f"#!/bin/sh\n{body}\n")
            (self.home / ".local" / "bin" / name).chmod(0o755)
        # A gate that runs on a busy box must not see the box: its live sp2-job-*.service units (`busy`) or stop one named like a test's job (`finish`).
        # job.sh puts ~/.local/bin ahead of everything, so these two stand in for systemd and sudo here; a test lists the units it wants (_fake_systemctl).
        _fake_systemctl(self, [])
        (self.home / ".local" / "bin" / "sudo").write_text('#!/bin/sh\n[ "$1" != -n ] || shift\nexec "$@"\n')
        (self.home / ".local" / "bin" / "sudo").chmod(0o755)
        # a lease re-arms the box's hard cap through sudo shutdown: never the real one (a gate runs on the lane box itself)
        (self.home / ".local" / "bin" / "shutdown").write_text('#!/bin/sh\necho "$@" > "$HOME/shutdown.args"\n')
        (self.home / ".local" / "bin" / "shutdown").chmod(0o755)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")} | {
            "HOME": str(self.home), "PATH": os.environ['PATH'], "SP2_NO_SYSTEMD": "1", "SP2_LANE_MEMGB": "50", "SP2_CAP_FILE": str(self.home / "max-min")}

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


def test_busy_is_a_fresh_lease_or_a_running_job_and_free_otherwise(tmp_path):
    """`busy` is what cloud-up --down asks before it stops the box (tools/cloud-guard.sh): exit 0 = busy, 1 = free."""
    h = Home(tmp_path)
    r = h.job("busy", "x")
    assert r.returncode == 1 and r.stdout == ""
    assert h.job("lease", "batch-1").returncode == 0
    r = h.job("busy", "x")
    assert r.returncode == 0 and r.stdout.strip() == "lease batch-1"
    old = time.time() - 3600
    os.utime(h.home / "lease" / "batch-1", (old, old))  # a batch that died an hour ago holds nothing
    assert h.job("busy", "x").returncode == 1
    h.job("lease", "batch-1")
    assert h.job("release", "batch-1").returncode == 0 and h.job("busy", "x").returncode == 1


def test_busy_sees_a_job_that_is_still_being_shipped_until_it_is_submitted_or_stale(tmp_path):
    """Between the first ship call and the submit the job has no unit and no process: only its jobs/<id>.shipping marker shows it."""
    h = Home(tmp_path)
    m = h.home / "jobs" / "j9.shipping"
    m.write_text("")
    r = h.job("busy", "x")
    assert r.returncode == 0 and r.stdout.strip() == "shipping j9"
    old = time.time() - 7200  # a ship that died two hours ago
    os.utime(m, (old, old))
    assert h.job("busy", "x").returncode == 1


def test_submit_removes_the_shipping_marker(tmp_path):
    h = Home(tmp_path)
    m = h.home / "jobs" / "j1.shipping"
    m.write_text("")
    assert h.job("submit", "j1", "1", "echo hi").stdout.strip() == "SUBMITTED" and not m.exists()  # the job itself holds the box from here
    h.wait_exit()


def test_busy_sees_a_process_working_in_a_job_dir(tmp_path):
    h = Home(tmp_path)
    p = subprocess.Popen(["sleep", "30"], cwd=h.home / "jobs" / "j1")
    try:
        if not Path(f"/proc/{p.pid}/cwd").exists():
            return  # (macOS has no /proc: the box is Linux)
        r = h.job("busy", "x")
        assert r.returncode == 0 and "process in ~/jobs" in r.stdout
    finally:
        p.kill()
        p.wait()


def _fake_systemctl(h, units):
    """`systemctl list-units '<glob>' …` over a unit list, the glob applied as systemd does."""
    (h.home / "units").write_text("".join(f"{u}.service loaded active running x\n" for u in units))
    f = h.home / ".local" / "bin" / "systemctl"
    f.write_text(f'#!/bin/sh\nwhile read -r u rest; do case $u in $2) echo "$u $rest" ;; esac; done < {h.home / "units"}\n')
    f.chmod(0o755)


def test_the_sp2_sampler_unit_is_not_busy_but_a_job_unit_is(tmp_path):
    """tools/clouddash's sp2-sampler (a systemd unit, cwd /) must not stop `cloud-up --down` from stopping an idle box."""
    h = Home(tmp_path)
    _fake_systemctl(h, ["sp2-sampler"])
    assert h.job("busy", "x").returncode == 1
    _fake_systemctl(h, ["sp2-sampler", "sp2-job-lane-x"])
    r = h.job("busy", "x")
    assert r.returncode == 0 and "job unit sp2-job-lane-x.service" in r.stdout and "sampler" not in r.stdout


def test_the_lane_is_told_the_jobs_gb_and_priority(tmp_path):
    """A job's memory per process (the caller's measured estimate) and lane priority reach the box's lane: it counts memory, a gate goes first."""
    h = Home(tmp_path)
    h.env |= {"SP2_JOB_GB": "3.45", "SP2_LANE_PRIO": "0"}
    assert h.job("submit", "j1", "2", "true").stdout.strip() == "SUBMITTED"
    h.wait_exit()
    assert (h.home / "lane.args").read_text().split() == ["50", "0", "-m", "3.45", "2"]  # box GB, priority, then lane.sh's own arguments


def test_a_job_with_no_estimate_is_charged_two_gb_and_the_normal_priority(tmp_path):
    h = Home(tmp_path)
    h.job("submit", "j1", "1", "true")
    h.wait_exit()
    assert (h.home / "lane.args").read_text().split() == ["50", "1", "-m", "2", "1"]
    assert (h.home / "lane.nostages").read_text().strip() == "1"  # (the box's ~/lane.sh has no tools/stages.py beside it: run bare)


@pytest.mark.skipif(sys.platform != "linux", reason="the box measures /proc")
def test_the_log_ends_with_the_jobs_peak_memory_for_the_caller_to_learn(tmp_path):
    h = Home(tmp_path)
    h.job("submit", "j1", "1", "sleep 5")  # (sampled every 2 s from the job's checkout)
    h.wait_exit()
    assert re.search(r"^@@SP2 peak_gb=\d+\.\d\d p=1$", (h.home / "jobs" / "j1.log").read_text(), re.M)


def test_the_box_the_gate_runs_on_is_not_seen(tmp_path):
    """The pytest gate runs on the warm box, beside the batch's real sp2-job-* units: `busy` counts only this test's units, and `finish` never stops a
    real unit (a test's job is called j1; the box may have a unit of that name)."""
    live = tmp_path / "live"
    live.mkdir()
    (live / "systemctl").write_text(f'#!/bin/sh\necho "$@" >> {live}/calls\n[ "$1" != list-units ] || echo "sp2-job-lane-real.service loaded active running x"\n')
    (live / "sudo").write_text(f'#!/bin/sh\necho "sudo $@" >> {live}/calls\n')
    for f in live.iterdir():
        f.chmod(0o755)
    h = Home(tmp_path)
    h.env["PATH"] = f"{live}:{h.env['PATH']}"  # the box's own systemctl and sudo are on the PATH the test inherits
    assert h.job("busy", "x").returncode == 1  # free: the real unit is not ours
    h.job("finish", "j1")  # (needs flock: only on the box; whatever its status, it must not reach the real systemctl or sudo)
    assert not (live / "calls").exists(), (live / "calls").read_text()


def test_a_resubmitted_id_is_running_not_lost_while_its_new_process_starts(tmp_path):
    """The earlier run's jobs/<id>.pid (a dead process) must not survive a submit: with it, `status` said EXIT 137 until the new drun wrote its own pid, and a
    caller that waits for the end (the cpu test below, on Linux) read an empty log of a job that had not started."""
    h = Home(tmp_path)
    (h.home / "jobs" / "j1.pid").write_text("999999")
    h.job("submit", "j1", "1", "sleep 1")
    assert not (h.home / "jobs" / "j1.pid").exists() or (h.home / "jobs" / "j1.pid").read_text().strip() != "999999"
    assert h.job("status", "j1").stdout.strip() == "RUNNING"
    h.wait_exit()


def test_an_opportunistic_job_has_a_lane_of_its_own_not_charged_to_the_guaranteed_jobs_ram(tmp_path):
    """SP2_OPP (cloud-run --opp, tools/cloud-batch-opp.sh): the job goes through its own lane (a slot a process), not the RAM-counted lane the guaranteed jobs share, so it
    neither waits behind a job's charged peak nor makes one wait."""
    h = Home(tmp_path)
    (h.home / "lane.sh").write_text('#!/bin/sh\necho "memgb=${SP2_LANE_MEMGB:-} slots=${SP2_LANE_SLOTS:-} dir=${SP2_LANE_DIR:-} prio=$SP2_LANE_PRIO" > "$HOME/lane.env"\nshift 3\n"$@"\n')
    h.job("submit", "j1", "2", "true")
    h.wait_exit()
    assert (h.home / "lane.env").read_text().split() == ["memgb=50", "slots=", "dir=", "prio=1"]
    h.env["SP2_OPP"] = "1"
    h.job("submit", "j1", "2", "true")
    h.wait_exit()
    assert (h.home / "lane.env").read_text().split() == ["memgb=", "slots=128", f"dir={h.home}/lane-opp", "prio=1"]


@pytest.mark.skipif(sys.platform != "linux", reason="the box's kernel kills by oom_score_adj")
def test_an_opportunistic_jobs_processes_are_the_kernels_first_victims(tmp_path):
    h = Home(tmp_path)
    h.env["SP2_OPP"] = "1"
    h.job("submit", "j1", "1", "cat /proc/self/oom_score_adj")
    h.wait_exit()
    assert "\n1000\n" in (h.home / "jobs" / "j1.log").read_text()
    del h.env["SP2_OPP"]
    h.job("submit", "j1", "1", "cat /proc/self/oom_score_adj")
    h.wait_exit()
    assert "\n1000\n" not in (h.home / "jobs" / "j1.log").read_text()


def test_a_worker_is_one_thread_so_more_processes_than_cores_never_means_threads_times_processes(tmp_path):
    """The batch admits on memory and may run more processes than the box has cores (tools/cloud-batch-cpu.sh): every BLAS / numexpr / numba thread pool is pinned to 1."""
    h = Home(tmp_path)
    h.job("submit", "j1", "1", "env")
    h.wait_exit()
    log = (h.home / "jobs" / "j1.log").read_text().split()
    for v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS", "NUMBA_NUM_THREADS"):
        assert f"{v}=1" in log, v


def _cpu_line(h):
    m = re.search(r"^@@SP2 cpu_s=(\d+\.\d) wall_s=(\d+) p=(\d+)$", (h.home / "jobs" / "j1.log").read_text(), re.M)
    return (float(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def test_the_log_ends_with_the_cpu_seconds_the_job_burned_for_the_caller_to_learn(tmp_path):
    """No systemd here (SP2_NO_SYSTEMD): the CPU time of the children the job's shell reaped (`times`), next to peak_gb; the batch learns cpu_s / wall_s / p."""
    h = Home(tmp_path)
    h.job("submit", "j1", "2", "i=0; while [ $i -lt 150000 ]; do i=$((i + 1)); done")
    h.wait_exit()
    got = _cpu_line(h)
    assert got and got[0] > 0.05 and got[2] == 2, (got, (h.home / "jobs" / "j1.log").read_text())


def test_under_systemd_the_cpu_seconds_are_the_units_cgroup_usage(tmp_path):
    """The unit's cgroup (v2) cpu.stat usage_usec is what systemd reports as CPUUsageNSec: children and leftovers included. Another cgroup (the ssh
    session's, where a nohup'd job lives) is never the job's: that falls back to the reaped children's time."""
    h = Home(tmp_path)
    (tmp_path / "cg" / "system.slice" / "sp2-job-j1.service").mkdir(parents=True)
    (tmp_path / "cg" / "system.slice" / "sp2-job-j1.service" / "cpu.stat").write_text("usage_usec 12345678\nuser_usec 1\nsystem_usec 2\n")
    (tmp_path / "cg" / "user.slice").mkdir()
    (tmp_path / "cg" / "user.slice" / "cpu.stat").write_text("usage_usec 999000000\n")
    (tmp_path / "proc_cgroup").write_text("0::/system.slice/sp2-job-j1.service\n")
    h.env |= {"SP2_PROC_CGROUP": str(tmp_path / "proc_cgroup"), "SP2_CGROUP_ROOT": str(tmp_path / "cg")}
    h.job("submit", "j1", "3", "true")
    h.wait_exit()
    got = _cpu_line(h)
    assert got and got[0] == 12.3 and got[2] == 3, (got, (h.home / "jobs" / "j1.log").read_text())
    (tmp_path / "proc_cgroup").write_text("0::/user.slice\n")  # the ssh session's cgroup: not the job's
    h.job("submit", "j1", "3", "true")
    h.wait_exit()
    got = _cpu_line(h)
    assert got and got[0] < 5, (got, (h.home / "jobs" / "j1.log").read_text())


def test_a_lease_re_arms_the_boxs_hard_cap(tmp_path):
    """The hard cap (`shutdown -h +MAX` at boot) stopped a box under a live batch (r5): a renewal pushes it MAX minutes past itself."""
    h = Home(tmp_path)
    assert h.job("lease", "batch-x").returncode == 0 and not (h.home / "shutdown.args").exists()  # no cap file: not a lane box
    (h.home / "max-min").write_text("240\n")
    assert h.job("lease", "batch-x").returncode == 0
    assert (h.home / "shutdown.args").read_text().split() == ["--no-wall", "-h", "+240"]
    assert (h.home / "lease" / "batch-x").exists()
    (h.home / ".local" / "bin" / "shutdown").write_text('#!/bin/sh\necho "Failed to schedule" >&2\nexit 1\n')
    r = h.job("lease", "batch-x")
    assert r.returncode == 1 and "re-arming the hard cap failed: Failed to schedule" in r.stderr  # never silent: r5's bug would come back unseen
    assert sorted(p.name for p in (h.home / "lease").iterdir()) == ["batch-x"]  # (every file there is a hold)
