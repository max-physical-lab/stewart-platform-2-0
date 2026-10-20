"""cloud_job (tools/cloud-follow.sh) after a submit whose answer was lost: NOTSTARTED may be run again (255), a box that does not say is
NOT (75: the batch requeues a 255, and a job that did start would run twice), and the job's S3 log or a later answer settles it."""

import subprocess
from pathlib import Path

FOLLOW = Path(__file__).resolve().parent.parent / "tools" / "cloud-follow.sh"


def _mk(tmp_path, name):
    (tmp_path / name).mkdir()
    return tmp_path / name


def _job(tmp_path, statuses, s3_has_log=False):
    """cloud_job with the box stubbed: the submit fails; `cloud_status` answers from `statuses` in turn (the last one repeats)."""
    (tmp_path / "answers").write_text("\n".join(statuses) + "\n")
    script = f"""
. {FOLLOW}
tool=t; jobid=j1; S3=s3://b; tmp={tmp_path}
cloud_submit() {{ return 1; }}
cloud_status() {{ local a; a=$(head -1 {tmp_path}/answers); [ "$(wc -l < {tmp_path}/answers)" -le 1 ] || sed -i.bak 1d {tmp_path}/answers; echo "$a"; }}
cloud_follow() {{ echo FOLLOWED; return 0; }}
s3_aws() {{ {"true" if s3_has_log else "false"}; }}
export SP2_SUBMIT_CHECK_N=3 SP2_SUBMIT_CHECK_S=0
cloud_job 1 cmd; echo "rc=$?"
"""
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60)
    return r.stdout.split(), r.stderr


def test_a_preemptible_job_is_submitted_with_sp2_opp(tmp_path):
    """cloud-run --opp (tools/cloud-batch-opp.sh) reaches the box's `job.sh submit` as SP2_OPP=1; a normal job carries none."""
    for opp, want in (("1", True), ("", False)):
        script = f"""
. {FOLLOW}
box=b; jobid=j1; job_gb=2; lane_prio=3; opp={opp}
q() {{ printf "'%s'" "$1"; }}
ssh_() {{ echo "$2" > {tmp_path}/cmd; echo SUBMITTED; }}
cloud_submit 2 'npm run x' out
"""
        assert subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30).returncode == 0
        cmd = (tmp_path / "cmd").read_text()
        assert ("SP2_OPP=1 sh job.sh submit j1 2" in cmd) == want and "SP2_LANE_PRIO=3" in cmd, cmd


def test_not_started_may_be_run_again(tmp_path):
    out, err = _job(tmp_path, ["NOTSTARTED"])
    assert out == ["rc=255"] and "could not start the job on the box" in err


def test_a_box_that_never_answers_is_not_a_job_that_did_not_start(tmp_path):
    out, err = _job(tmp_path, ["UNREACHABLE"])
    assert out == ["rc=75"] and "not running it again blind" in err


def test_a_later_answer_or_the_jobs_s3_log_settles_it(tmp_path):
    assert _job(tmp_path, ["UNREACHABLE", "UNREACHABLE", "RUNNING"])[0] == ["FOLLOWED", "rc=0"]  # it did start: follow it
    assert _job(_mk(tmp_path, "a"), ["UNREACHABLE", "NOTSTARTED"])[0] == ["rc=255"]
    assert _job(_mk(tmp_path, "b"), ["UNREACHABLE"], s3_has_log=True)[0] == ["FOLLOWED", "rc=0"]
