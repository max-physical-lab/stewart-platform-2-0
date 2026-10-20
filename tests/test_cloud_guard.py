"""Nobody stops the warm box under work (tools/cloud-guard.sh), and a stopped lane box is resumed before a new one is
launched (tools/cloud-lib.sh cloud_lane_or_resume, cloud_start, tools/cloud-run.sh). The fake aws/ssh/curl are test_cloud_stop.py's."""

import os
import subprocess
import time
from pathlib import Path

import pytest
from test_cloud_stop import LANE, TOOLS, Env


# --- nobody stops the box under work (tools/cloud-guard.sh) ---

def _stopped(e):
    return bool(e.called("stop-instances") or e.called("terminate-instances"))


@pytest.mark.parametrize("flag", ["--down", "--terminate"])
def test_down_refuses_while_the_box_has_a_job_unit_a_process_or_a_lease(tmp_path, flag):
    e = Env(tmp_path, FAKE_LANE_ROW=LANE, FAKE_BUSY="job unit sp2-job-lane-x.service")
    r = e.run("cloud-up.sh", flag)
    assert r.returncode == 3 and "refused to stop i-lane" in r.stderr and "job unit sp2-job-lane-x" in r.stderr, r.stderr
    assert not _stopped(e), e.calls()
    assert any("-- busy" in c for c in e.ssh_calls())


def test_force_stops_a_busy_box_anyway(tmp_path):
    e = Env(tmp_path, FAKE_LANE_ROW=LANE, FAKE_BUSY="lease batch-x")
    r = e.run("cloud-up.sh", "--down", "--force")
    assert r.returncode == 0 and e.called("stop-instances"), r.stderr


def test_down_goes_ahead_when_the_box_says_it_is_free(tmp_path):
    e = Env(tmp_path, FAKE_LANE_ROW=LANE)
    assert e.run("cloud-up.sh", "--down").returncode == 0 and e.called("stop-instances")


def test_a_box_that_cannot_be_asked_is_not_a_free_box_so_it_is_refused_unless_forced(tmp_path):
    e = Env(tmp_path, FAKE_LANE_ROW=LANE, FAKE_BUSY_RC="255", SP2_GUARD_RETRY_S="0")
    r = e.run("cloud-up.sh", "--down")
    assert r.returncode == 3 and "did not answer whether it is busy" in r.stderr and not _stopped(e), r.stderr
    assert len([c for c in e.ssh_calls() if "-- busy" in c]) == 2  # asked twice
    assert Env(tmp_path / "f" if (tmp_path / "f").mkdir() is None else tmp_path, FAKE_LANE_ROW=LANE, FAKE_BUSY_RC="255").run("cloud-up.sh", "--down", "--force").returncode == 0


def test_one_dropped_answer_is_retried_not_taken_for_free(tmp_path):
    e = Env(tmp_path, FAKE_LANE_ROW=LANE, FAKE_BUSY_FLAKY="1", FAKE_BUSY="job unit sp2-job-x.service", SP2_GUARD_RETRY_S="0")
    r = e.run("cloud-up.sh", "--down")
    assert r.returncode == 3 and "job unit sp2-job-x" in r.stderr and not _stopped(e), r.stderr  # the second ask said busy
    e2 = Env(tmp_path / "g" if (tmp_path / "g").mkdir() is None else tmp_path, FAKE_LANE_ROW=LANE, FAKE_BUSY_FLAKY="1", SP2_GUARD_RETRY_S="0")
    assert e2.run("cloud-up.sh", "--down").returncode == 0 and e2.called("stop-instances")  # the second ask said free


def test_down_refuses_while_a_batch_run_here_is_alive(tmp_path):
    (tmp_path / "q.tsv.run").write_text(f"{os.getpid()} {tmp_path}/batch-x\n")
    e = Env(tmp_path, FAKE_LANE_ROW=LANE, SP2_BATCH_QUEUE=str(tmp_path / "q.tsv"))
    r = e.run("cloud-up.sh", "--down")
    assert r.returncode == 3 and "cloud-batch run is alive" in r.stderr and not _stopped(e), r.stderr
    (tmp_path / "q.tsv.run").write_text(f"2147483646 {tmp_path}/batch-x\n")  # a dead pid: no hold
    assert Env(tmp_path / "e2" if (tmp_path / "e2").mkdir() is None else tmp_path, FAKE_LANE_ROW=LANE,
               SP2_BATCH_QUEUE=str(tmp_path / "q.tsv")).run("cloud-up.sh", "--down").returncode == 0


@pytest.mark.parametrize(("status", "age", "refused"), [
    ("busy=4 slots=40 running=1 queued=3 t=1", 5, True),      # running jobs, rewritten a moment ago
    ("busy=0 slots=40 running=0 queued=2 t=1", 5, True),      # nothing started yet but work is queued
    ("busy=0 slots=40 running=0 queued=0 t=1", 5, False),     # drained: the batch is ending
    ("busy=4 slots=40 running=1 queued=3 t=1", 3600, False),  # a batch that died long ago
])
def test_down_reads_the_batch_status_file(tmp_path, status, age, refused):
    d = tmp_path / "co" / "design" / "out" / "cloud" / "batch-x"
    d.mkdir(parents=True)
    (d / "status").write_text(status + "\n")
    old = time.time() - age
    os.utime(d / "status", (old, old))
    e = Env(tmp_path, FAKE_LANE_ROW=LANE, SP2_GUARD_ROOTS=str(tmp_path / "co"))
    r = e.run("cloud-up.sh", "--down")
    assert (r.returncode == 3) == refused, (r.returncode, r.stderr)
    assert _stopped(e) == (not refused)


def test_a_batch_runs_own_end_drops_its_lease_and_is_not_refused_by_itself(tmp_path):
    (tmp_path / "q.tsv.run").write_text(f"{os.getpid()} {tmp_path}/batch-x\n")
    e = Env(tmp_path, FAKE_LANE_ROW=LANE, SP2_BATCH_QUEUE=str(tmp_path / "q.tsv"))
    r = e.run("cloud-up.sh", "--down", "--batch-finish", "batch-x")
    assert r.returncode == 0 and e.called("stop-instances"), r.stderr
    assert any("-- release batch-x" in c for c in e.ssh_calls())


def _status(root, name, text, age=5):
    d = root / "design" / "out" / "cloud" / name
    d.mkdir(parents=True)
    (d / "status").write_text(text + "\n")
    t = time.time() - age
    os.utime(d / "status", (t, t))


def test_a_batch_runs_own_end_does_not_count_its_own_status_but_counts_every_other(tmp_path):
    """--batch-finish used to skip the local check altogether: it could stop the box under an old runner (no lease) or another batch."""
    co = tmp_path / "co"
    _status(co, "batch-x", "busy=0 slots=40 running=0 queued=3 t=1")  # its own, interrupted with jobs still queued: not a reason
    e = Env(tmp_path, FAKE_LANE_ROW=LANE, SP2_GUARD_ROOTS=str(co))
    r = e.run("cloud-up.sh", "--down", "--batch-finish", "batch-x")
    assert r.returncode == 0 and e.called("stop-instances"), r.stderr
    _status(co, "batch-y", "busy=8 slots=40 running=1 queued=0 t=1")  # another batch (an old runner has no lease on the box)
    e2 = Env(tmp_path / "two" if (tmp_path / "two").mkdir() is None else tmp_path, FAKE_LANE_ROW=LANE, SP2_GUARD_ROOTS=str(co))
    r = e2.run("cloud-up.sh", "--down", "--batch-finish", "batch-x")
    assert r.returncode == 3 and "batch-y" in r.stderr and not _stopped(e2), r.stderr


def test_a_batch_runs_own_end_is_refused_by_another_live_runner_file(tmp_path):
    (tmp_path / "q.tsv.run").write_text(f"{os.getpid()} {tmp_path}/batch-other\n")
    e = Env(tmp_path, FAKE_LANE_ROW=LANE, SP2_BATCH_QUEUE=str(tmp_path / "q.tsv"))
    r = e.run("cloud-up.sh", "--down", "--batch-finish", "batch-x")
    assert r.returncode == 3 and "cloud-batch run is alive" in r.stderr and not _stopped(e), r.stderr


def test_a_batch_runs_own_end_still_refuses_while_another_job_or_batch_is_on_the_box(tmp_path):
    e = Env(tmp_path, FAKE_LANE_ROW=LANE, FAKE_BUSY="job unit sp2-job-other.service")
    r = e.run("cloud-up.sh", "--down", "--batch-finish", "batch-x")
    assert r.returncode == 3 and not _stopped(e), r.stderr
    assert any("-- release batch-x" in c for c in e.ssh_calls())  # its own hold is gone either way


def test_lease_and_release_go_to_the_box(tmp_path):
    e = Env(tmp_path, FAKE_LANE_ROW=LANE)
    assert e.run("cloud-up.sh", "--lease", "batch-x").returncode == 0
    assert e.run("cloud-up.sh", "--release", "batch-x").returncode == 0
    calls = e.ssh_calls()
    assert any("-- lease batch-x" in c for c in calls) and any("-- release batch-x" in c for c in calls)
    assert not _stopped(e)
    assert e.run("cloud-up.sh", "--lease", "a b;rm").returncode != 0  # a name is a plain word


def test_check_is_the_boxs_answer(tmp_path):
    assert Env(tmp_path, FAKE_LANE_ROW=LANE).run("cloud-up.sh", "--check").returncode == 0
    assert Env(tmp_path / "x" if (tmp_path / "x").mkdir() is None else tmp_path).run("cloud-up.sh", "--check").returncode == 1  # no lane running


# --- resume before launching ---

def _lib(e, script):
    return subprocess.run(["bash", "-c", f'set -u; . {TOOLS}/cloud-lib.sh; tool=t tmp={e.tmp}; iid=; box=; {script}'],
                          env=e.env | {"SP2_CLOUD_PROFILE_WAIT": "0", "SP2_CLOUD_START_RETRY": "0"}, capture_output=True, text=True, timeout=60)


STOPPED = "2026-10-20T01:00:00.000Z\ti-old\tstopped"


def test_lane_or_resume_starts_the_stopped_box_and_keeps_it_for_the_lane(tmp_path):
    e = Env(tmp_path, FAKE_STOPPED=STOPPED)
    r = _lib(e, 'cloud_lane_or_resume; echo "lane=$lane_id ip=$lane_ip iid=[$iid]"')
    assert r.returncode == 0, r.stderr
    assert "lane=i-old ip=203.0.113.9 iid=[]" in r.stdout  # iid empty: cloud_cleanup would terminate it
    assert e.called("start-instances") and not e.called("run-instances"), e.calls()
    assert (e.state / "lane").read_text().split() == ["i-old", "203.0.113.9"]
    assert not (e.state / "resume.lock").exists()


def test_lane_or_resume_leaves_a_running_lane_alone(tmp_path):
    e = Env(tmp_path, FAKE_LANE_ROW=LANE, FAKE_STOPPED=STOPPED)
    r = _lib(e, 'cloud_lane_or_resume; echo "lane=$lane_id"')
    assert "lane=i-lane" in r.stdout and not e.called("start-instances"), e.calls()


def test_a_stopped_box_that_will_not_start_is_reported_not_replaced(tmp_path):
    e = Env(tmp_path, FAKE_STOPPED=STOPPED, FAKE_START_FAIL="1")
    r = _lib(e, 'cloud_lane_or_resume; echo "lane=[$lane_id] stopped=$stopped_id"')
    assert "lane=[] stopped=i-old" in r.stdout and not e.called("run-instances"), (r.stdout, e.calls())


def test_nothing_running_and_nothing_stopped_leaves_both_empty_for_the_caller_to_launch(tmp_path):
    r = _lib(Env(tmp_path), 'cloud_lane_or_resume; echo "lane=[$lane_id] stopped=[${stopped_id:-}]"')
    assert "lane=[] stopped=[]" in r.stdout, r.stderr


def test_callers_resume_one_at_a_time_under_a_lock(tmp_path):
    e = Env(tmp_path, FAKE_STOPPED=STOPPED)
    e.state.mkdir()
    (e.state / "resume.lock").mkdir()  # someone is resuming right now
    p = subprocess.Popen(["bash", "-c", f'set -u; . {TOOLS}/cloud-lib.sh; tool=t tmp={tmp_path}; iid=; box=; cloud_lane_or_resume; echo got=$lane_id'],
                         env=e.env | {"SP2_CLOUD_LOCK_POLL": "0.1", "SP2_CLOUD_PROFILE_WAIT": "0"}, stdout=subprocess.PIPE, text=True)
    time.sleep(0.6)
    assert p.poll() is None and not e.called("start-instances")  # it waits
    (e.state / "resume.lock").rmdir()
    assert "got=i-old" in p.communicate(timeout=30)[0]


def test_a_full_spot_quota_starts_the_stopped_lane_instead_of_failing(tmp_path):
    """2026-10-20: the stopped persistent spot counts toward the quota, so every new launch failed."""
    e = Env(tmp_path, FAKE_STOPPED=STOPPED, FAKE_RUN_ERR="An error occurred (MaxSpotInstanceCountExceeded): Max spot instance count exceeded")
    r = _lib(e, 'cloud_start spot c8g.8xlarge oneshot 120 0 x 0; echo "rc=$? resumed=$resumed iid=$iid"')
    assert "rc=0 resumed=1 iid=i-old" in r.stdout, (r.stdout, r.stderr)
    assert e.called("run-instances") and e.called("start-instances")
    assert not any("cloud-boot" in c for c in e.ssh_calls())  # no bootstrap: the stopped box kept its disk


def test_a_full_quota_with_nothing_stopped_fails_with_the_aws_text(tmp_path):
    e = Env(tmp_path, FAKE_RUN_ERR="An error occurred (MaxSpotInstanceCountExceeded): Max spot instance count exceeded")
    r = _lib(e, 'cloud_start spot c8g.8xlarge oneshot 120 0 x 0; echo "rc=$? resumed=$resumed"')
    assert "rc=1 resumed=0" in r.stdout and "MaxSpotInstanceCountExceeded" in r.stderr, (r.stdout, r.stderr)


def _cloud_run(e):
    root = Path(__file__).resolve().parent.parent
    return subprocess.run(["bash", str(TOOLS / "cloud-run.sh"), "HEAD", "true"], env=e.env | {"SP2_CLOUD_PROFILE_WAIT": "0", "SP2_CLOUD_START_RETRY": "0"},
                          capture_output=True, text=True, timeout=120, cwd=root)


def test_cloud_run_resumes_a_stopped_lane_box_and_never_launches_another(tmp_path):
    """2026-10-20: the cold path launched a new box per job; the stopped lane box held the spot quota, so all failed."""
    e = Env(tmp_path, FAKE_STOPPED=STOPPED)
    r = _cloud_run(e)
    assert "restarted i-old" in r.stderr and e.called("start-instances"), (r.stdout, r.stderr)
    assert not e.called("run-instances") and not e.called("terminate-instances"), e.calls()  # (the fake box then fails the ship: 69)


def test_cloud_run_does_not_launch_when_the_stopped_lane_box_will_not_start(tmp_path):
    e = Env(tmp_path, FAKE_STOPPED=STOPPED, FAKE_START_FAIL="1")
    r = _cloud_run(e)
    assert r.returncode == 69 and "would not start; not launching another" in r.stderr, (r.returncode, r.stderr)
    assert not e.called("run-instances"), e.calls()


def test_gc_keeps_a_running_lane_box_and_its_spot_request(tmp_path):
    """cloud-gc terminated every sp2 instance but a recently stopped lane box: it would have killed a batch's box."""
    row = "i-up\tc8g.8xlarge\trunning\t2026-10-20T00:00:00.000Z\tspot\tlane\tNone"
    e = Env(tmp_path, FAKE_ACTIVE="i-up", FAKE_ROW=row, FAKE_REQS="sr-1\ti-up")
    r = e.run("cloud-gc.sh")
    assert r.returncode == 0 and "keeping running lane box i-up" in r.stdout, (r.stdout, r.stderr)
    assert not e.called("terminate-instances") and not e.called("cancel-spot-instance-requests"), e.calls()
    e2 = Env(tmp_path / "two" if (tmp_path / "two").mkdir() is None else tmp_path, FAKE_ACTIVE="i-one",
             FAKE_ROW="i-one\tc8g.8xlarge\trunning\t2026-10-20T00:00:00.000Z\tspot\toneshot\tNone")
    assert e2.run("cloud-gc.sh").returncode == 0 and e2.called("terminate-instances")  # an orphaned one-shot box still goes
