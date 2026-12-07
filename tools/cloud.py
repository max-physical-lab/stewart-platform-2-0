#!/usr/bin/env python3
"""The lab's cloud tier, by hand: one AWS Batch job on a Spot box (deploy/cloud/: scale-to-zero, minvCpus 0) per `submit`.
Money rules are in deploy/cloud/batch.yaml (Spot only, 14-day expiry, nothing always-on); this file only runs them.

  uv run python tools/cloud.py submit [--vcpus N] [--mem-gb G] [--timeout-s S] [-o path …] -- <cmd…>
        bundle this checkout's HEAD + web/assets + cad/out (uploaded once per code+products), submit the job; prints its id
        -o paths (repo-relative, files or dirs) come back with `fetch`; the command runs with the synced venv first on PATH
  uv run python tools/cloud.py status [id]            one job (attempts, exit code, wall time) or the active and recent jobs
  uv run python tools/cloud.py log <id> [--follow]    the job's CloudWatch log (14 days)
  uv run python tools/cloud.py fetch <id>             outputs back under design/out/cloud/<id>/ (exit_code beside them)
  uv run python tools/cloud.py cancel <id>            cancel a queued job, terminate a running one
  uv run python tools/cloud.py capacity               compute environment, running instances, spot price now, month-to-date cost
Limits: vCPUs <= 32 and memory <= 60 GB (one c8g/c7g.8xlarge); 3 attempts (a spot reclaim is retried, a command exit is final);
the attempt timeout defaults to 3600 s and is set per submit with --timeout-s (at most 6 h).
Needs the `aws` CLI with the lab profile, zstd on this Mac, and the stack up (deploy/cloud/up.sh). SP2_CLOUD_REPO overrides the checkout."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import cloud_aws as aws
import cloud_bundle as bundle

ROOT = Path(__file__).resolve().parent.parent
MAX_VCPUS = 32
MAX_MEM_GB = 60
ATTEMPTS = 3
TIMEOUT_S = 3600  # the default; --timeout-s overrides per submit (the job definition's default is the same)
MAX_TIMEOUT_S = 21600
ACTIVE = ("SUBMITTED", "PENDING", "RUNNABLE", "STARTING", "RUNNING")
JOB_ID = re.compile(r"^[0-9a-f-]{36}$")  # a Batch job id (a UUID); it names a directory here, so it is checked


def die(msg: str) -> None:
    print(json.dumps({"ok": False, "why": msg}, ensure_ascii=False), file=sys.stderr)
    sys.exit(1)


def repo_dir() -> Path:
    return Path(os.environ.get("SP2_CLOUD_REPO") or ROOT)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def submit_payload(
    name: str, queue: str, jobdef: str, bucket: str, key: str, script: str, vcpus: int, mem_mb: int, timeout_s: int = TIMEOUT_S, n_outputs: int = 0
) -> dict:
    return {
        "jobName": name,
        "jobQueue": queue,
        "jobDefinition": jobdef,
        "containerOverrides": {
            "command": ["sh", "-c", script],
            "environment": [
                {"name": "CLOUD_BUCKET", "value": bucket},
                {"name": "CLOUD_BUNDLE", "value": key},
                {"name": "CLOUD_OUTPUTS", "value": str(n_outputs)},
            ],  # fetch checks out/ against it (describe-jobs)
            "resourceRequirements": [{"type": "VCPU", "value": str(vcpus)}, {"type": "MEMORY", "value": str(mem_mb)}],
        },
        "retryStrategy": {"attempts": ATTEMPTS, "evaluateOnExit": [{"action": "RETRY", "onStatusReason": "Host EC2*"}, {"action": "EXIT", "onExitCode": "*"}]},
        "timeout": {"attemptDurationSeconds": timeout_s},
        "tags": aws.LAB_TAG,
        "propagateTags": True,
    }


def cmd_submit(a: argparse.Namespace) -> None:
    cmd = a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd
    if not cmd:
        die("submit needs a command after --")
    if not 1 <= a.vcpus <= MAX_VCPUS or not 1 <= a.mem_gb <= MAX_MEM_GB:
        die(f"limits: 1..{MAX_VCPUS} vCPUs and 1..{MAX_MEM_GB} GB (one 32-vCPU Spot box)")
    if not 60 <= a.timeout_s <= MAX_TIMEOUT_S:
        die(f"limits: the attempt timeout is 60..{MAX_TIMEOUT_S} s")
    try:
        outputs = [bundle.normalize_output(o) for o in a.o]
    except ValueError as e:
        die(str(e))
    repo = repo_dir()
    sha = git(repo, "rev-parse", "HEAD")
    dirty = git(repo, "status", "--porcelain")
    if dirty:
        print(f"warning: {len(dirty.splitlines())} uncommitted paths are not in the bundle (it is HEAD {sha[:7]})", file=sys.stderr)
    out = aws.stack_outputs()
    key = bundle.bundle_key(sha, bundle.assets_digest(repo))
    uploaded = False
    if not aws.object_exists(out["BucketName"], key):
        with tempfile.TemporaryDirectory() as td:
            local = Path(td) / "bundle.tar.zst"
            bundle.build_bundle(repo, local)
            aws.upload(local, f"s3://{out['BucketName']}/{key}")
        uploaded = True
    payload = submit_payload(
        f"mpl-{sha[:7]}-{int(dt.datetime.now().timestamp())}",
        out["JobQueue"],
        out["JobDefinition"],
        out["BucketName"],
        key,
        bundle.job_script(cmd, outputs),
        a.vcpus,
        a.mem_gb * 1024,
        a.timeout_s,
        n_outputs=len(outputs),
    )
    res = aws.call_json("batch", "submit-job", "--cli-input-json", json.dumps(payload))
    print(
        json.dumps(
            {
                "id": res["jobId"],
                "name": res["jobName"],
                "bundle": key,
                "bundle_uploaded": uploaded,
                "vcpus": a.vcpus,
                "mem_gb": a.mem_gb,
                "timeout_s": a.timeout_s,
                "outputs": outputs,
            },
            indent=1,
        )
    )


def describe(job_id: str) -> dict:
    if not JOB_ID.match(job_id):
        die(f"not a Batch job id: {job_id}")
    res = aws.call_json("batch", "describe-jobs", "--jobs", job_id)
    jobs = res["jobs"] if isinstance(res, dict) else []
    if not jobs:
        die(f"no job {job_id} (jobs are kept for a while; `cloud.py status` lists the recent ones)")
    return jobs[0]


def summarize(job: dict) -> dict:
    c = job.get("container", {})
    started, stopped = job.get("startedAt"), job.get("stoppedAt")
    return {
        "id": job["jobId"],
        "name": job.get("jobName"),
        "status": job["status"],
        "reason": job.get("statusReason", ""),
        "attempts": len(job.get("attempts", [])),
        "exit_code": c.get("exitCode"),
        "log_stream": c.get("logStreamName"),
        "wall_s": round((stopped - started) / 1000, 1) if started and stopped else None,
    }


def cmd_status(a: argparse.Namespace) -> None:
    if a.id:
        print(json.dumps(summarize(describe(a.id)), indent=1))
        return
    queue = aws.stack_outputs()["JobQueue"]
    rows = []
    for st in (*ACTIVE, "SUCCEEDED", "FAILED"):
        res = aws.call_json("batch", "list-jobs", "--job-queue", queue, "--job-status", st, "--max-results", "10")
        rows += [{"id": j["jobId"], "name": j.get("jobName"), "status": st} for j in res["jobSummaryList"]]
    print(json.dumps(rows, indent=1))


def cmd_log(a: argparse.Namespace) -> None:
    stream = summarize(describe(a.id))["log_stream"]
    if not stream:
        die(f"job {a.id} has no log stream yet (not started)")
    argv = ["aws", "--region", aws.REGION, "logs", "tail", aws.LOG_GROUP, "--log-stream-names", stream, "--since", "14d", "--format", "short"]
    sys.exit(subprocess.call(argv + (["--follow"] if a.follow else [])))


def declared_outputs(job: dict) -> int:
    env = (job.get("container") or {}).get("environment") or []
    return next((int(e["value"]) for e in env if e.get("name") == "CLOUD_OUTPUTS"), 0)


def cmd_fetch(a: argparse.Namespace) -> None:
    if not JOB_ID.match(a.id):
        die(f"not a Batch job id: {a.id}")
    job = describe(a.id)
    # The job uploads its outputs and exit_code only as its last step, so a job that has not ended has nothing final to fetch.
    if job["status"] not in ("SUCCEEDED", "FAILED"):
        die(f"fetch: job {a.id} is {job['status']}; its outputs come back once it has ended (`cloud.py status {a.id}`)")
    bucket = aws.stack_outputs()["BucketName"]
    dest = repo_dir() / "design" / "out" / "cloud" / a.id
    dest.mkdir(parents=True, exist_ok=True)
    base = f"s3://{bucket}/runs/{a.id}"
    if aws.run("s3", "sync", f"{base}/out/", str(dest), "--only-show-errors").returncode:
        die("fetch: the outputs could not be synced (is the job's output prefix there? `cloud.py status <id>`)")
    # No exit_code means the job was killed before its final upload (its attempt timeout, or a crash): not a success.
    if aws.run("s3", "cp", f"{base}/exit_code", str(dest / "exit_code"), "--only-show-errors").returncode:
        die(f"fetch: no exit_code under runs/{a.id}/: the job ended without its final upload (killed at its timeout or crashed)")
    files = sum(1 for p in dest.rglob("*") if p.is_file())
    want = declared_outputs(job)
    if want and files == 0:
        die(f"fetch: the job declared {want} output(s) but out/ is empty (the command wrote none, or it was killed first)")
    print(json.dumps({"dest": str(dest), "files": files, "exit_code_saved": True, "exit_code": job.get("container", {}).get("exitCode")}, indent=1))


def cmd_cancel(a: argparse.Namespace) -> None:
    job = describe(a.id)
    verb = "terminate-job" if job["status"] in ("STARTING", "RUNNING") else "cancel-job"
    res = aws.run("batch", verb, "--job-id", a.id, "--reason", "cancelled by cloud.py")
    if res.returncode:
        die(res.stderr.decode(errors="replace").strip())
    print(json.dumps({"ok": True, "id": a.id, "was": job["status"], "verb": verb}, indent=1))


def cmd_capacity(a: argparse.Namespace) -> None:
    now = dt.datetime.now(dt.timezone.utc)
    ce_name = aws.stack_outputs()["ComputeEnvironment"]
    ce = aws.describe_ce(ce_name)
    cr = ce.get("computeResources", {})
    print(
        json.dumps(
            {
                "compute_environment": {
                    "status": ce.get("status"),
                    "state": ce.get("state"),
                    "min_vcpus": cr.get("minvCpus"),
                    "desired_vcpus": cr.get("desiredvCpus"),
                    "max_vcpus": cr.get("maxvCpus"),
                    "status_reason": ce.get("statusReason", ""),
                },
                "instances": aws.running_instances(),
                "spot_usd_per_hour_now": aws.spot_prices(now),
                "month_to_date_usd": aws.month_to_date(now.date()),
            },
            indent=1,
        )
    )


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="cloud", description=(__doc__ or "").split("\n")[0])
    sub = ap.add_subparsers(dest="verb", required=True)
    sm = sub.add_parser("submit")
    sm.add_argument("--vcpus", type=int, default=MAX_VCPUS)
    sm.add_argument("--mem-gb", type=int, default=56)
    sm.add_argument("--timeout-s", type=int, default=TIMEOUT_S)
    sm.add_argument("-o", action="append", default=[])
    sm.add_argument("cmd", nargs=argparse.REMAINDER)
    st = sub.add_parser("status")
    st.add_argument("id", nargs="?")
    lg = sub.add_parser("log")
    lg.add_argument("id")
    lg.add_argument("--follow", action="store_true")
    for name in ("fetch", "cancel"):
        sub.add_parser(name).add_argument("id")
    sub.add_parser("capacity")
    return ap


def main(argv: list[str]) -> int:
    a = build_parser().parse_args(argv)
    handlers = {"submit": cmd_submit, "status": cmd_status, "log": cmd_log, "fetch": cmd_fetch, "cancel": cmd_cancel, "capacity": cmd_capacity}
    try:
        handlers[a.verb](a)
    except aws.AwsError as e:
        die(str(e))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
