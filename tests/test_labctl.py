"""tools/labctl.py (the lab's compute front door): status with one Mac unreachable, jobs merging the three sources, a manual pause that the
lane watchdog leaves stopped, prio reordering the lane queue, and move refusing a started job. This Mac is the real lane (a temp
SP2_LANE_DIR); the other Mac is a fake ssh that always answers "down" (FAKE_SSH_DOWN), so nothing here reaches felix or oscar."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from tests.lane_harness import env as lane_env, reaped  # noqa: F401 — autouse: lanes torn down at the end
from tests.waiting import first_value, wait_until

ROOT = Path(__file__).resolve().parent.parent
LABCTL = ROOT / "tools" / "labctl.py"
LANE = ROOT / "tools" / "lane.sh"
FELIX_JOB = ROOT / "tools" / "felix-job.sh"
SSH_DOWN = """#!/bin/sh
echo "ssh: connect to host (fake) port 22: Operation timed out" >&2
exit 255
"""


class Lab:
    def __init__(self, tmp: Path, slots: str = "4") -> None:
        self.tmp = tmp
        self.bin = tmp / "bin"
        self.bin.mkdir()
        (self.bin / "ssh").write_text(SSH_DOWN)
        (self.bin / "ssh").chmod(0o755)
        (tmp / "avail").write_text("12.0\n")
        (tmp / "down").write_text("")
        self.env = lane_env(
            tmp,
            slots,
            SP2_PLAT_MACHINE="oscar",
            SP2_PLAT_AVAIL_FILE=str(tmp / "avail"),
            SP2_STATE_DIR=str(tmp / "state"),
            HOME=str(tmp / "home"),
            PATH=f"{self.bin}:{os.environ['PATH']}",
            FAKE_SSH_DOWN=str(tmp / "down"),
        )
        (tmp / "home").mkdir()

    def labctl(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(LABCTL), *args], env=self.env, capture_output=True, text=True, timeout=120, cwd=ROOT)

    def status(self) -> dict:
        r = self.labctl("status", "--json")
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)

    def jobs(self) -> list[dict]:
        r = self.labctl("jobs", "--json")
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)["jobs"]

    def lane(self, *args: str) -> subprocess.Popen[str]:
        return subprocess.Popen(["sh", str(LANE), *args], env=self.env, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)

    def running(self, pid: int) -> dict | None:
        return next((j for j in self.jobs() if j["id"] == f"lane:oscar:{pid}" and j["state"] in ("running", "paused")), None)


def stat_of(pid: int) -> str:
    return subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


def test_status_has_this_mac_and_marks_the_unreachable_one(tmp_path):
    """status: this Mac reports its RAM, slots and queue; the other Mac (ssh down) is {reachable: false, why} in one quick line."""
    lab = Lab(tmp_path, slots="4")
    st = lab.status()
    assert st["oscar"]["reachable"] is True and st["oscar"]["slots"]["total"] == 4 and st["oscar"]["slots"]["free"] == 4
    assert {"total_gb", "avail_gb", "swap_mb", "load"} <= set(st["oscar"]["mem"]) and st["oscar"]["queue"] == []
    assert st["felix"] == {"reachable": False, "why": "ssh: connect to host (fake) port 22: Operation timed out"}


def test_jobs_merges_lane_run_and_stage_records(tmp_path):
    """jobs: a running lane job, a detached run (felix-job.sh's record) and a pipeline stage record (stages.py's state file) on one list."""
    lab = Lab(tmp_path)
    lane_p = lab.lane("-m", "0.5", "1", "sleep", "30")
    run_id = f"abc123-{os.getpid()}"
    try:
        assert first_value(lambda: lab.running(lane_p.pid), 30, "the lane job to run") is not None
        start = subprocess.run(
            ["sh", str(FELIX_JOB), "start", run_id, "/tmp/labctl-test-run", "abc123", "abc1", "1", "", "sleep 30", "sleep 30", "", ""],
            env=lab.env,
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert start.returncode == 0, start.stderr
        stage_dir = tmp_path / "state" / "jobs"
        stage_dir.mkdir(parents=True)
        (stage_dir / "build-abc123-1.json").write_text(
            json.dumps(
                {
                    "id": "build-abc123-1",
                    "name": "build",
                    "sha": "abc123",
                    "cwd": str(ROOT),
                    "status": str(tmp_path / "nope.json"),
                    "argv": [],
                    "lane": None,
                    "from": 1,
                    "state": "running",
                    "pid": 1,
                    "pid_started": "x",
                    "boot": "x",
                    "started": time.time(),
                    "resume_of": None,
                    "resumed_by": None,
                    "current": 1,
                    "note": None,
                    "stages": [{"n": 1, "cmd": "sleep 1", "log": "stage.log", "state": "running"}],
                }
            )
        )
        jobs = first_value(
            lambda: (lambda js: js if {"lane", "run", "stage"} <= {j["kind"] for j in js} else None)(lab.jobs()), 30, "lane, run and stage jobs listed"
        )
        by_kind = {j["kind"]: j for j in jobs}
        assert by_kind["lane"]["id"] == f"lane:oscar:{lane_p.pid}" and by_kind["lane"]["machine"] == "oscar"
        assert by_kind["run"]["id"] == run_id and by_kind["run"]["state"] == "running"
        assert by_kind["stage"]["id"] == "build-abc123-1" and by_kind["stage"]["stage"] == "1/1"
    finally:
        subprocess.run(["sh", str(FELIX_JOB), "cancel", run_id, "15"], env=lab.env, cwd=ROOT, capture_output=True)
        lane_p.kill()


def test_manual_pause_is_held_by_the_watchdog_until_resume(tmp_path):
    """pause SIGSTOPs the lane job's tree and records a manual hold; the memguard watchdog, with memory plenty, does not continue it;
    resume continues it. (Before the hold, the watchdog resumed the oldest stopped job on its own.)"""
    lab = Lab(tmp_path)
    p = lab.lane("-m", "0.5", "1", "sleep", "60")
    jid = f"lane:oscar:{p.pid}"
    try:
        first_value(lambda: lab.running(p.pid), 30, "the lane job to run")
        r = lab.labctl("pause", jid)
        assert r.returncode == 0, r.stdout + r.stderr
        assert json.loads(r.stdout)["ok"] is True
        kids = subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True, text=True).stdout.split()
        assert kids and all("T" in stat_of(int(k)) for k in kids), "the job tree is not stopped"
        assert (lab.running(p.pid) or {}).get("state") == "paused"
        dog = subprocess.Popen(
            ["sh", str(LANE), "--memguard"],
            env=lab.env | {"SP2_LANE_WATCH_TICK": "0.2", "SP2_LANE_SETTLE_S": "0", "SP2_LANE_WATCH_IDLE_S": "60"},
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            time.sleep(2.0)
            assert all("T" in stat_of(int(k)) for k in kids), "the watchdog resumed a manually paused job"
        finally:
            dog.send_signal(signal.SIGINT)
            dog.wait(timeout=30)
        assert all("T" in stat_of(int(k)) for k in kids), "the watchdog exit released a manual hold"
        r = lab.labctl("resume", jid)
        assert r.returncode == 0, r.stdout + r.stderr
        wait_until(lambda: all("T" not in stat_of(int(k)) for k in kids), 10, "the job continued")
        assert (lab.running(p.pid) or {}).get("state") == "running"
    finally:
        p.kill()


def test_prio_moves_a_queued_request_to_the_front(tmp_path):
    """prio renames a waiting ticket to key 0 (its waiter follows the rename by pid): it is first in the queue, and the ticket is not
    recreated under its old name."""
    lab = Lab(tmp_path, slots="2")
    holder = lab.lane("-m", "0.5", "2", "sleep", "60")
    first = lab.lane("-m", "0.5", "1", "sleep", "1")
    second = lab.lane("-m", "0.5", "1", "sleep", "1")
    try:
        first_value(lambda: lab.running(holder.pid), 30, "the holder to take both slots")

        def queue_pids() -> list[int]:
            return [q["pid"] for q in lab.status()["oscar"]["queue"]]

        first_value(lambda: queue_pids() if len(queue_pids()) == 2 else None, 30, "both waiters queued")
        r = lab.labctl("prio", f"lane:oscar:{second.pid}")
        assert r.returncode == 0, r.stdout + r.stderr
        assert json.loads(r.stdout)["ticket"] == f"0-{second.pid}-1"
        time.sleep(2.5)  # a waiter rewrites its ticket each round: the old name must not come back
        names = sorted(p.name for p in (tmp_path / "lane" / "queue").iterdir() if f"-{second.pid}-" in p.name)
        assert names == [f"0-{second.pid}-1"], names
        assert lab.status()["oscar"]["queue"][0]["pid"] == second.pid
    finally:
        for p in (holder, first, second):
            p.kill()


def test_move_refuses_a_started_job(tmp_path):
    """move withdraws only a request still queued; a job that has started is refused with the reason, and nothing is sent anywhere."""
    lab = Lab(tmp_path)
    p = lab.lane("-m", "0.5", "1", "sleep", "60")
    try:
        first_value(lambda: lab.running(p.pid), 30, "the lane job to run")
        r = lab.labctl("move", f"lane:oscar:{p.pid}", "felix")
        out = json.loads(r.stdout)
        assert r.returncode == 1 and out["ok"] is False and "running" in out["why"], out
    finally:
        p.kill()


def test_move_reports_a_refused_resubmission_instead_of_moved(tmp_path, monkeypatch):
    """move withdraws the queued request, then resubmits on the other Mac. A refusal there (run.sh exits before the job began) used to come back
    as moved_to with ok. Now the refusal is the answer: ok false, the reason, and the words to resubmit. This Mac is a fake: a repo whose
    run.sh says `place: felix` on the dry run and refuses the real one (exit 69)."""
    sys.path.insert(0, str(ROOT / "tools"))  # (labctl's modules sit beside it, not in a package)
    from labctl_hosts import MacHost  # pyright: ignore[reportMissingImports]  (tools/ is on sys.path above)
    from labctl_ctl import move  # pyright: ignore[reportMissingImports]  # tools/ is on sys.path above (not a package)

    lane_dir = tmp_path / "lane"
    (lane_dir / "queue").mkdir(parents=True)
    monkeypatch.setenv("SP2_LANE_DIR", str(lane_dir))
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    (repo / "tools" / "run.sh").write_text('case " $* " in *" --dry "*) echo "place: felix — forced"; exit 0;; esac\necho "run: felix refused" >&2; exit 69\n')
    (lane_dir / "queue" / "5-999999-1").write_text(f"{repo}\n4\n1\necho\nhi\n")
    job = {"kind": "lane", "state": "queued", "pid": 999999, "ticket": "5-999999-1"}
    res = move(MacHost("oscar", None), job, "felix")
    assert res["ok"] is False, res
    assert "refused" in res["why"] and "run.sh" in res["why"], res


def test_rerun_runs_felix_run_in_this_checkout_not_in_the_callers_directory(tmp_path, monkeypatch):
    """felix-run.sh --rerun reads the job's commit from the git repo it runs in; labctl rerun from a folder that is no checkout (the org
    session's) used to fail after printing 'rerunning'. The call now runs in ROOT. Recorded, not run: subprocess.call is captured."""
    import types

    sys.path.insert(0, str(ROOT / "tools"))
    import labctl  # pyright: ignore[reportMissingImports]  # tools/ is on sys.path above (not a package)

    seen = {}
    monkeypatch.setattr(
        labctl, "find_job", lambda ident: (types.SimpleNamespace(name="felix", target=None), {"kind": "run", "state": "lost", "rerunnable": True, "id": ident})
    )
    monkeypatch.setattr(labctl.subprocess, "call", lambda argv, cwd=None, env=None: seen.update(cwd=cwd, argv=argv) or 0)
    monkeypatch.chdir(tmp_path)  # not a git checkout
    assert labctl.cmd_rerun(types.SimpleNamespace(id="job-1")) == 0
    assert seen["cwd"] == ROOT


def test_stage_rows_names_a_python_that_cannot_import_hwc_with_the_remedy(tmp_path, monkeypatch):
    """The stages listing runs in the checkout's python; one without hwc.ops answers the reason and the remedy, not a traceback."""
    sys.path.insert(0, str(ROOT / "tools"))  # (labctl's modules sit beside it, not in a package)
    from labctl_hosts import MacHost, stage_rows  # pyright: ignore[reportMissingImports]  (tools/ is on sys.path above)

    venv = tmp_path / "venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").write_text("#!/bin/sh\nexit 1\n")
    (venv / "python").chmod(0o755)
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(tmp_path / "venv"))
    rows, why = stage_rows(MacHost("local", None))
    assert rows == [] and why.startswith("run uv sync there"), why
