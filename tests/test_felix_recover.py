"""Felix run recovery (review round 1): a finished job's uncollected outputs survive the next run's sweep; a start whose reply was lost keeps
its job and worktree; a job lost to a reboot is shown `lost (rerunnable)` and `--rerun` starts it again from its beginning; felix-gc keeps a
job that ended now though it started days ago; `cancel` sends the signal it is given. Same fake felix as tests/test_felix_job.py."""

import json
import os
import shlex
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

from tests.lane_harness import env as lane_env, reaped  # noqa: F401 — autouse: lanes torn down at the end
from tests.test_felix_job import FELIX_GC, FELIX_RUN, ROOT, Sandbox, TICKS, mirror_has, meta_run, start_client, until

FELIX_JOB = ROOT / "tools" / "felix-job.sh"


def run_felix(s: Sandbox, *args: str, timeout: float = 240.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["sh", str(FELIX_RUN), *args], cwd=s.client, env=s.env, capture_output=True, text=True, timeout=timeout
    )


def machine_goes(rec: Path) -> None:
    """The job's group dies and no rc is written. Back once the group is gone: its dead processes keep it until init collects them, up to
    2 s in a container whose init looks now and then."""
    group = int((rec / "pgid").read_text())
    os.killpg(group, signal.SIGKILL)

    def gone() -> bool:
        try:
            os.killpg(group, 0)
        except (
            OSError
        ):  # (macOS: EPERM for a group of dead processes only; tools/felix-job.sh's alive() takes either as gone)
            return True
        return False

    until(gone)
    assert not (rec / "rc").exists()


def test_a_finished_job_with_uncollected_outputs_keeps_its_worktree_through_the_next_run(tmp_path):
    s = Sandbox(tmp_path)
    jid = "deadbeef00-4242"
    rec = s.home / "sp2-state" / "jobs" / jid
    rec.mkdir(parents=True)
    (rec / "rc").write_text("0\n")  # ended, outputs not collected, not cancelled
    (rec / "meta.json").write_text("{}\n")
    wt = Path(
        f"{s.run_marker}{jid}"
    )  # the sandbox's own run marker (tools/lane-lib.sh SP2_RUN_MARKER), not the real /tmp (#602)
    wt.mkdir()
    (wt / "result.txt").write_text("the output\n")
    left = Path(
        f"{s.run_marker}deadbeef01-4243"
    )  # a run with no record: the sweep takes it, which says that the sweep ran
    left.mkdir()
    old = time.time() - 7200
    os.utime(wt, (old, old))
    try:
        r = run_felix(s, "-m", "0.5", "1", "HEAD", "true")
        assert r.returncode == 0, r.stderr
        until(lambda: not left.exists(), 60)  # (in the background: a run does not wait for it)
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
    p, _out = start_client(s, TICKS.format(n=12))
    until(lambda: len(s.records()) == 1)
    (rec,) = s.records()
    until(lambda: mirror_has(s, b"tick 2\n"))
    os.killpg(p.pid, signal.SIGKILL)  # the client goes
    p.wait()
    machine_goes(rec)
    jobs = run_felix(s, "--jobs").stdout
    assert f"{rec.name}  lost (rerunnable)" in jobs, jobs
    r = run_felix(s, "--rerun", rec.name, timeout=300)
    assert r.returncode == 0, r.stderr
    assert "exit 0" in r.stdout, r.stdout
    new = next(x for x in s.records() if x != rec)
    assert "tick 12" in (new / "log").read_text()
    assert TICKS.format(n=12) in (new / "meta.json").read_text(), "the rerun is the same command"


def test_felix_gc_keeps_a_job_that_ended_now_though_it_started_days_ago(tmp_path):
    s = Sandbox(tmp_path)
    jid = "cafe0001-777"
    rec = s.home / "sp2-state" / "jobs" / jid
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
    subprocess.run(
        ["sh", str(FELIX_JOB), "start", jid, str(tmp_path / "run"), "HEAD", "HEAD", "1", "", cmd, cmd, "", ""],
        env=env,
        check=True,
        capture_output=True,
    )
    until(ready.exists, 30)
    subprocess.run(["sh", str(FELIX_JOB), "cancel", jid, "2"], env=env, check=True, capture_output=True)
    assert marker.exists() and marker.read_text().strip() == "got-int", "cancel 2 did not deliver INT to the job"


def test_a_rerun_refuses_when_a_shipped_input_changed_since_the_job_started(tmp_path):
    """--rerun ships the inputs from this checkout as they are now. The record keeps each input's digest from the start; an input that changed
    (or has no digest, from an older record) makes the rerun a different job, so it is refused and nothing new starts."""
    s = Sandbox(tmp_path)
    (s.client / "input.txt").write_text("v1\n")
    p = subprocess.Popen(
        ["sh", str(FELIX_RUN), "-m", "0.5", "-i", "input.txt", "1", "HEAD", TICKS.format(n=12)],
        cwd=s.client,
        env=s.env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    until(lambda: len(s.records()) == 1)
    (rec,) = s.records()
    until(lambda: mirror_has(s, b"tick 2\n"))
    os.killpg(p.pid, signal.SIGKILL)
    p.wait()
    machine_goes(rec)
    (s.client / "input.txt").write_text("v2\n")  # the input is rebuilt before the rerun
    r = run_felix(s, "--rerun", rec.name)
    assert r.returncode == 1, (r.returncode, r.stdout, r.stderr)
    assert "input.txt is not the bytes the job started with" in r.stderr, r.stderr
    assert len(s.records()) == 1, "a refused rerun started a job anyway"


@pytest.mark.parametrize(
    "folder", ["jobs", "runs"]
)  # runs: a record from a felix-job.sh before #1064, read by a client that moved on
def test_attach_to_a_lost_job_exits_nonzero_and_says_it_is_lost_and_how_to_rerun(tmp_path, folder):
    """A job the machine lost (no rc, no live group) is not reported as merely `has no rc`: attach exits nonzero, names the loss, and gives the
    rerun command (nothing reruns it by itself; a reboot is not survived)."""
    s = Sandbox(tmp_path)
    jid = "lost0001-1"
    rec = s.home / "sp2-state" / folder / jid
    rec.mkdir(parents=True)
    (rec / "meta.json").write_text(
        json.dumps(
            {
                "id": jid,
                "sha": "HEAD",
                "short": "HEAD",
                "cmd": "echo hi",
                "n": 1,
                "gb": "",
                "run": "/nonexistent",
                "started": time.time(),
                "ins": [],
                "ins_sha": [],
                "outs": [],
            }
        )
    )
    (rec / "log").write_text("hi\n")
    (rec / "pgid").write_text("999999\n")  # no such process group: the job is gone and wrote no rc
    r = run_felix(s, "--attach", jid)
    assert r.returncode != 0, (r.returncode, r.stdout, r.stderr)
    assert f"sh tools/felix-run.sh --rerun {jid}" in r.stderr, r.stderr
