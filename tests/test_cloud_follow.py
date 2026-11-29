"""tools/cloud-follow.sh: a job whose box is gone ends 255 (requeued) at once, not when the S3 log stops for good (X15).

Runs the real functions with stubs for ssh, S3 and AWS: the ssh is down, the box is what each case says.
"""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HEAD = """
set -u
ssh_() { return 255; }                       # the link is down
s3_aws() { return 1; }                       # S3 has no log and no status yet
plat_size() { wc -c < "$1" | tr -d ' '; }
q() { printf %s "$1"; }
sleep() { :; }
cloud_find_lane() { lane_id=$FAKE_ID; lane_t=$FAKE_T; lane_ip= lane_type=; }
cloud_open_door() { :; }
S3=s3://test; tool=test; box=b; jobid=j1; tmp=$(mktemp -d)
job_iso=2026-11-29T04:00:00
source tools/cloud-follow.sh
"""


def run(body: str, **env) -> subprocess.CompletedProcess:
    base = {**os.environ, "SP2_FOLLOW_POLL": "0", "SP2_FOLLOW_CHECK": "0", "SP2_FOLLOW_LOST": "100000"}
    return subprocess.run(["bash", "-c", HEAD + body], cwd=ROOT, env={**base, **env}, capture_output=True,
                          text=True, timeout=60)


@pytest.mark.parametrize("lane_id, lane_t, lost", [
    ("", "", True),                              # no box running: stopped, or none
    ("i-1", "2026-11-29T04:31:12.000Z", True),   # restarted after the job's submit (04:00)
    ("i-1", "2026-11-29T03:10:00.000Z", False),  # launched before the submit: the job's box, still up
])
def test_lost_check_by_box(lane_id, lane_t, lost):
    r = run('cloud_lost_check && echo LOST || echo ALIVE', FAKE_ID=lane_id, FAKE_T=lane_t)
    assert r.stdout.strip() == ("LOST" if lost else "ALIVE"), r.stderr


def test_unknown_when_aws_does_not_answer():
    r = run('cloud_find_lane() { return 1; }; cloud_lost_check && echo LOST || echo UNKNOWN')
    assert r.stdout.strip() == "UNKNOWN", r.stderr


def test_no_submit_time_means_unknown():
    r = run('job_iso=; cloud_lost_check && echo LOST || echo UNKNOWN', FAKE_ID="", FAKE_T="")
    assert r.stdout.strip() == "UNKNOWN", r.stderr


def test_follow_exits_255_when_the_box_is_gone():
    r = run('cloud_follow; echo "rc=$?"', FAKE_ID="", FAKE_T="")
    assert "rc=255" in r.stdout, (r.stdout, r.stderr)
    assert "exit 255" in r.stderr


def test_follow_keeps_going_while_the_box_is_the_jobs():
    # ssh down, box alive and older than the job: the follower must not give up (checked a few rounds, then stopped)
    r = run('cloud_follow & pid=$!; sleep 0; for i in 1 2 3 4 5; do kill -0 $pid 2>/dev/null || break; done; '
            'kill -0 $pid 2>/dev/null && echo STILL_FOLLOWING || echo ENDED; kill $pid 2>/dev/null; wait 2>/dev/null; true',
            FAKE_ID="i-1", FAKE_T="2026-11-29T03:10:00.000Z")
    assert "STILL_FOLLOWING" in r.stdout, (r.stdout, r.stderr)
