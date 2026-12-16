"""The suite-hosted shard's pytest cap (#129): above the slowest healthy shard measured on 12-02 (shard 8: 1534 s of step wall), and the job's
limit leaves room for the cap, its kill-after, the setup and the upload (5 min). Read from the workflow text, so a change to either is judged."""

import re
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "suite-hosted.yml"
SLOWEST_HEALTHY_SHARD_S = (
    1534  # run 46844361970, shard 8 of 10: the step's wall time, uncapped (pytest itself: 1493.82 s)
)
SETUP_UPLOAD_MARGIN_S = 300


def test_the_shard_cap_is_above_the_slowest_healthy_shard_and_the_job_limit_holds_it():
    text = WORKFLOW.read_text()
    cap = re.search(r"timeout --signal=INT --kill-after=(\d+) (\d+) uv run pytest", text)
    assert cap, "the pytest step's timeout is not found"
    kill_after, cap_s = int(cap.group(1)), int(cap.group(2))
    job = re.search(r"  shard:\n(?:.*\n)*?    timeout-minutes: (\d+)", text)
    assert job, "the shard job's timeout-minutes is not found"
    job_s = int(job.group(1)) * 60
    assert cap_s > SLOWEST_HEALTHY_SHARD_S, (
        f"cap {cap_s} s would interrupt a healthy shard that takes {SLOWEST_HEALTHY_SHARD_S} s"
    )
    assert cap_s + kill_after + SETUP_UPLOAD_MARGIN_S <= job_s, (
        f"job limit {job_s} s leaves less than {SETUP_UPLOAD_MARGIN_S} s past cap + kill-after"
    )
