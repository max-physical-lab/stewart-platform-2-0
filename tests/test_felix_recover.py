"""Felix run recovery (review round 1): a finished job's uncollected outputs survive the next run's sweep; a start whose reply was lost keeps
its job and worktree; a job lost to a reboot is shown `lost (rerunnable)` and `--rerun` starts it again from its beginning; felix-gc keeps a
job that ended now though it started days ago; `cancel` sends the signal it is given. Same fake felix as tests/test_felix_job.py."""

import os
import shlex
import shutil
import signal
import subprocess
import time
from pathlib import Path

from tests.lane_harness import env as lane_env, reaped  # noqa: F401 — autouse: lanes torn down at the end
from tests.test_felix_job import FELIX_GC, FELIX_RUN, ROOT, Sandbox, TICKS, mirror_has, meta_run, start_client, until

FELIX_JOB = ROOT / "tools" / "felix-job.sh"


def run_felix(s: Sandbox, *args: str, timeout: float = 240.0) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", str(FELIX_RUN), *args], cwd=s.client, env=s.env, capture_output=True, text=True, timeout=timeout)


def test_a_finished_job_with_uncollected_outputs_keeps_its_worktree_through_the_next_run(tmp_path):
    s = Sandbox(tmp_path)
    jid = "deadbeef00-4242"
    rec = s.home / "sp2-state" / "runs" / jid
    rec.mkdir(parents=True)
    (rec / "rc").write_text("0\n")  # ended, outputs not collected, not cancelled
    (rec / "meta.json").write_text("{}\n")
    wt = Path("/tmp") / f"sp2-run-{jid}"  # the run marker is the real /tmp (tools/lane-lib.sh)
    wt.mkdir()
    (wt / "result.txt").write_text("the output\n")
    old = time.time() - 7200
    os.utime(wt, (old, old))
    try:
        r = run_felix(s, "-m", "0.5", "1", "HEAD", "true")
        assert r.returncode == 0, r.stderr
        assert (wt / "result.txt").exists(), "the next run's sweep removed a finished job's uncollected outputs"
    finally:
        shutil.rmtree(wt, ignore_errors=True)


def test_a_start_whose_reply_was_lost_keeps_its_running_job_and_worktree(tmp_path):
    s = Sandbox(tmp_path)
    (tmp_path / "drop-start").write_text("")  # the fake ssh runs the start on felix, then loses the reply
    r = run_felix(s, "-m", "0.5", "1", "HEAD", "echo hi")
    assert r.returncode == 75, (r.returncode, r.stderr)
    assert "--attach" in r.stderr, r.stderr
    (rec,) = s.records()
    wt = meta_run(rec)
    assert wt.exists(), "a start whose reply was lost cleaned up a job that is on felix"
    until(lambda: (rec / "rc").exists(), 60)
    a = run_felix(s, "--attach", rec.name)
    assert a.returncode == 0, a.stderr


def test_a_job_lost_to_a_reboot_shows_rerunnable_and_reruns_from_its_start(tmp_path):
    s = Sandbox(tmp_path)
    p, _out = start_client(s, TICKS.format(n=60))
    until(lambda: len(s.records()) == 1)
    (rec,) = s.records()
    until(lambda: mirror_has(s, b"tick 2\n"))
    os.killpg(p.pid, signal.SIGKILL)  # the client goes
    p.wait()
    os.killpg(int((rec / "pgid").read_text().strip()), signal.SIGKILL)  # the machine goes: the job's group dies, no rc is written
    until(lambda: not (rec / "rc").exists())
    time.sleep(0.5)
    jobs = run_felix(s, "--jobs").stdout
    assert f"{rec.name}  lost (rerunnable)" in jobs, jobs
    r = run_felix(s, "--rerun", rec.name, timeout=300)
    assert r.returncode == 0, r.stderr
    assert "exit 0" in r.stdout, r.stdout
    new = next(x for x in s.records() if x != rec)
    assert "tick 60" in (new / "log").read_text()
    assert TICKS.format(n=60) in (new / "meta.json").read_text(), "the rerun is the same command"


def test_felix_gc_keeps_a_job_that_ended_now_though_it_started_days_ago(tmp_path):
    s = Sandbox(tmp_path)
    jid = "cafe0001-777"
    rec = s.home / "sp2-state" / "runs" / jid
    rec.mkdir(parents=True)
    (rec / "meta.json").write_text("{}\n")
    old = time.time() - 5 * 86400  # started five days ago ...
    os.utime(rec / "meta.json", (old, old))
    (rec / "rc").write_text("0\n")  # ... and ended a moment ago: its outputs are not collected yet
    subprocess.run(["git", "-C", str(s.repo), "update-ref", f"refs/runs/{jid}/ref", "HEAD"], check=True)
    r = subprocess.run(["sh", str(FELIX_GC), "-n"], cwd=s.client, env=s.env, capture_output=True, text=True)
    assert f"delete refs/runs/{jid}" not in r.stdout, r.stdout + r.stderr


def test_cancel_sends_the_signal_it_was_given(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home)}
    marker, ready = tmp_path / "got", tmp_path / "ready"
    cmd = f"trap 'echo got-int > {shlex.quote(str(marker))}; exit 3' INT; : > {shlex.quote(str(ready))}; while :; do sleep 0.1; done"
    jid = "c1-1"
    subprocess.run(["sh", str(FELIX_JOB), "start", jid, str(tmp_path / "run"), "HEAD", "HEAD", "1", "", cmd, cmd, ""],
                   env=env, check=True, capture_output=True)
    until(ready.exists, 30)
    subprocess.run(["sh", str(FELIX_JOB), "cancel", jid, "2"], env=env, check=True, capture_output=True)
    assert marker.exists() and marker.read_text().strip() == "got-int", "cancel 2 did not deliver INT to the job"
