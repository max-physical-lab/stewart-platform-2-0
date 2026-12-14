"""deploy/cloud/ and tools/cloud.py fetch with a fake `aws` on PATH (no AWS is reached). Proves: down.sh and up.sh change only the
template's MaxvCpus parameter (one owner of maxvCpus, through deploy); the job role writes runs/ only and reads bundles/ only; the
budget action (the spend guard) is in the template; the region is one setting and only the home region's stack takes the guard's
parameters and refuses --delete; fetch refuses an unfinished job, a missing exit_code and an empty out/ for a job
that declared outputs."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CLOUD = ROOT / "deploy" / "cloud"
TOOLS = ROOT / "tools"
JOB = "0f1e2d3c-4b5a-4968-8777-665544332211"
HOME = {"SP2_CLOUD_REGION": "ap-northeast-1"}
FAKE_AWS = """#!/bin/sh
# records each call (one line per argv word, then <<END>>); answers from $FAKE_AWS_DIR/<service>_<op>.out / .rc
region=
if [ "$1" = --region ]; then region=$2; shift 2; fi
{ for a in "$@"; do printf '%s\\n' "$a"; done; [ -z "$region" ] || printf '%s\\n' --region "$region"; echo '<<END>>'; } >> "$FAKE_AWS_LOG"
key="$1_$2"
[ ! -e "$FAKE_AWS_DIR/$key.out" ] || cat "$FAKE_AWS_DIR/$key.out"
[ ! -e "$FAKE_AWS_DIR/$key.rc" ] || exit "$(cat "$FAKE_AWS_DIR/$key.rc")"
exit 0
"""


class Fake:
    def __init__(self, tmp: Path) -> None:
        self.dir = tmp / "answers"
        self.dir.mkdir()
        self.log = tmp / "calls.log"
        self.log.write_text("")
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        (bin_dir / "aws").write_text(FAKE_AWS)
        (bin_dir / "aws").chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "FAKE_AWS_DIR": str(self.dir),
            "FAKE_AWS_LOG": str(self.log),
            "SP2_CLOUD_ALERT_EMAIL": "alert@example.invalid",
            "SP2_CLOUD_CREDIT_BALANCE_USD": "100",
        }  # up.sh has no default: the test names its own
        self.answer("ec2_describe-vpcs", "vpc-1\n")
        self.answer("ec2_describe-subnets", "subnet-a\tsubnet-b\n")

    def answer(self, key: str, text: str, rc: int | None = None) -> None:
        (self.dir / f"{key}.out").write_text(text)
        if rc is not None:
            (self.dir / f"{key}.rc").write_text(str(rc))

    def calls(self) -> list[list[str]]:
        recs = self.log.read_text().split("<<END>>\n")
        return [r.splitlines() for r in recs if r.strip()]

    def find(self, *prefix: str) -> list[list[str]]:
        return [c for c in self.calls() if c[: len(prefix)] == list(prefix)]


def sh(f: Fake, script: str, *args: str, extra: dict | None = None) -> subprocess.CompletedProcess[str]:
    env = {**f.env, **(extra or {})}
    return subprocess.run(["sh", str(CLOUD / script), *args], env=env, capture_output=True, text=True, timeout=120)


def job_json(status: str, env: list[dict] | None = None) -> str:
    container = {"exitCode": 0, "logStreamName": "mpl/default/abc"}
    if env is not None:
        container["environment"] = env
    return json.dumps({"jobs": [{"jobId": JOB, "jobName": "mpl-test", "status": status, "container": container, "attempts": []}]})


def deploy_overrides(f: Fake) -> list[str]:
    """The parameter overrides of the last stack deploy (down.sh and up.sh both deploy; the last one is the run's own)."""
    deploy = f.find("cloudformation", "deploy")[-1]
    return [w for w in deploy if "=" in w and not w.startswith("--")]


# -- the park/unpark owner: the template parameter ------------------------------------------------------------------------------


def test_down_parks_by_the_maxvcpus_parameter_not_out_of_band(tmp_path):
    f = Fake(tmp_path)
    f.answer("cloudformation_describe-stack-resource", "arn:ce")
    r = sh(f, "down.sh")
    assert r.returncode == 0, r.stderr
    assert f.find("batch", "update-compute-environment") == [], "maxvCpus must be set through the stack, or up.sh cannot restore it"
    assert "MaxvCpus=0" in deploy_overrides(f)


def test_up_restores_the_maxvcpus_parameter_after_down(tmp_path):
    f = Fake(tmp_path)
    assert sh(f, "up.sh").returncode == 0
    assert "MaxvCpus=32" in deploy_overrides(f)
    (tmp_path / "again").mkdir()
    f2 = Fake(tmp_path / "again")
    assert sh(f2, "down.sh").returncode == 0 and sh(f2, "up.sh").returncode == 0
    assert "MaxvCpus=32" in deploy_overrides(f2)


def test_up_refuses_without_the_alert_address(tmp_path):
    f = Fake(tmp_path)
    f.env.pop("SP2_CLOUD_ALERT_EMAIL")
    assert sh(f, "up.sh", extra=HOME).returncode != 0 and not f.find("cloudformation", "deploy")


# -- the region: one setting ---------------------------------------------------------------------------------------------------


def test_up_deploys_to_the_region_file_and_takes_no_guard_parameters_outside_home(tmp_path):
    f = Fake(tmp_path)
    f.env.pop("SP2_CLOUD_REGION", None)
    f.env.pop("SP2_CLOUD_ALERT_EMAIL")
    r = sh(f, "up.sh")
    assert r.returncode == 0, r.stderr
    deploy = f.find("cloudformation", "deploy")[-1]
    assert deploy[deploy.index("--region") + 1] == (CLOUD / "region").read_text().strip() != "ap-northeast-1"
    assert {"VpcId=vpc-1", "SubnetIds=subnet-a,subnet-b"} <= set(deploy_overrides(f))
    assert not [w for w in deploy_overrides(f) if w.startswith(("AlertEmail=", "CreditBalanceUsd="))]


def test_the_home_stack_takes_the_guard_parameters_and_is_never_deleted(tmp_path):
    f = Fake(tmp_path)
    assert sh(f, "up.sh", extra=HOME).returncode == 0
    guard = f.find("cloudformation", "deploy")[-1]
    assert "guard.yaml" in guard and "AlertEmail=alert@example.invalid" in guard and "CreditBalanceUsd=100" in guard
    assert sh(f, "down.sh", "--delete", extra=HOME).returncode != 0 and not f.find("cloudformation", "delete-stack")


@pytest.mark.parametrize("env", [{}, HOME])
def test_the_tool_and_the_scripts_read_the_same_region(env):
    want = env.get("SP2_CLOUD_REGION") or (CLOUD / "region").read_text().strip()
    base = {k: v for k, v in os.environ.items() if k != "SP2_CLOUD_REGION"}
    got = subprocess.run(
        [sys.executable, "-c", "import cloud_aws; print(cloud_aws.REGION)"], cwd=TOOLS, env={**base, **env}, capture_output=True, text=True, timeout=60
    )
    assert got.stdout.strip() == want, got.stderr


def test_the_template_of_every_region_has_no_budget_type():
    assert "AWS::Budgets::" not in "".join(x for x in _template().splitlines() if not x.lstrip().startswith("#"))


def test_every_account_wide_resource_is_the_home_regions_only():
    t = _template()
    for name in ("SpotFleetRole", "InstanceRole", "InstanceProfile", "BatchServiceLinkedRole", "SpendGuardPolicy", "BudgetActionRole", "ParkQueueRole"):
        assert "Condition: Home" in _resource(t, name), name
    for name in ("Bucket", "JobRole", "ComputeEnvironment", "JobQueue", "JobDefinition"):
        assert "Condition: Home" not in _resource(t, name), name


# -- the template: job role and spend guard -----------------------------------------------------------------------------------


def _template(name: str = "batch.yaml") -> str:
    return (CLOUD / name).read_text()


def test_job_role_writes_runs_only_and_reads_bundles_only():
    t = _template()
    role = t[t.index("  JobRole:") : t.index("  SecurityGroup:")]
    assert re.search(r"Action: s3:GetObject\n\s+Resource: !Sub \$\{Bucket\.Arn\}/bundles/\*", role), role
    assert re.search(r"Action: s3:PutObject\n\s+Resource: !Sub \$\{Bucket\.Arn\}/runs/\*", role), role
    assert "s3:ListBucket" not in role, "the job never lists the bucket"
    assert "/*\n" not in role.replace("/bundles/*", "").replace("/runs/*", "")


def _resource(t: str, name: str) -> str:
    """The template's resource `name`: its header up to the next resource's header (two-space indent, then the logical id)."""
    start = t.index(f"\n  {name}:\n") + 1
    end = re.search(r"\n  [A-Za-z]\w*:\n", t[start:])
    return t[start:] if end is None else t[start : start + end.start()]


def test_spend_guard_is_a_budget_action_on_the_existing_budget():
    """Two budget actions on the stack's own credit budget: ACTUAL at the guard threshold, FORECASTED at 100 %. Both attach the spend-guard policy."""
    t = _template()
    assert "BudgetName: mpl-credit-guard" in _resource(_template("guard.yaml"), "CreditBudget")
    for name, notification, threshold in (
        ("SpendGuardActionActual", "ACTUAL", "!Ref GuardThresholdPercent"),
        ("SpendGuardActionForecast", "FORECASTED", "100"),
    ):
        action = _resource(_template("guard.yaml"), name)
        assert "Type: AWS::Budgets::BudgetsAction" in action, name
        assert "BudgetName: !Ref CreditBudget" in action, name
        assert "ActionType: APPLY_IAM_POLICY" in action and "ApprovalModel: AUTOMATIC" in action, name
        assert f"NotificationType: {notification}" in action, name
        assert f"ActionThresholdValue: {threshold}" in action, name
    deny = t[t.index("  SpendGuardPolicy:") : t.index("  BudgetActionRole:")]
    assert "Effect: Deny" in deny and "ec2:RunInstances" in deny and "batch:SubmitJob" in deny


# -- fetch: refuse what is not a finished job's complete output ------------------------------------------------------------------


def cloud_fetch(f: Fake, repo: Path) -> subprocess.CompletedProcess[str]:
    env = {**f.env, "SP2_CLOUD_REPO": str(repo)}
    return subprocess.run([sys.executable, str(TOOLS / "cloud.py"), "fetch", JOB], env=env, capture_output=True, text=True, timeout=120)


def fetch_repo(tmp: Path) -> Path:
    repo = tmp / "checkout"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def stack_answers(f: Fake) -> None:
    f.answer(
        "cloudformation_describe-stacks",
        json.dumps(
            [
                {"OutputKey": "BucketName", "OutputValue": "b"},
                {"OutputKey": "JobQueue", "OutputValue": "q"},
                {"OutputKey": "JobDefinition", "OutputValue": "d"},
                {"OutputKey": "ComputeEnvironment", "OutputValue": "ce"},
            ]
        ),
    )


@pytest.mark.parametrize("status", ["RUNNING", "RUNNABLE", "STARTING"])
def test_fetch_refuses_a_job_that_has_not_ended(tmp_path, status):
    f = Fake(tmp_path)
    stack_answers(f)
    f.answer("batch_describe-jobs", job_json(status))
    r = cloud_fetch(f, fetch_repo(tmp_path))
    assert r.returncode == 1 and not f.find("s3", "sync"), r.stderr


def test_fetch_refuses_when_the_exit_code_was_never_uploaded(tmp_path):
    """A job killed at its timeout never reaches its final upload: no exit_code, so fetch must not report success."""
    f = Fake(tmp_path)
    stack_answers(f)
    f.answer("batch_describe-jobs", job_json("FAILED"))
    f.answer("s3_cp", "", rc=1)
    r = cloud_fetch(f, fetch_repo(tmp_path))
    assert r.returncode == 1 and "exit_code" in r.stderr, (r.stdout, r.stderr)


def test_fetch_refuses_an_empty_out_for_a_job_that_declared_outputs(tmp_path):
    f = Fake(tmp_path)
    stack_answers(f)
    f.answer("batch_describe-jobs", job_json("SUCCEEDED", env=[{"name": "CLOUD_OUTPUTS", "value": "2"}]))
    r = cloud_fetch(f, fetch_repo(tmp_path))
    assert r.returncode == 1 and "out/" in r.stderr, (r.stdout, r.stderr)


def test_fetch_of_a_finished_job_with_no_declared_outputs_is_fine(tmp_path):
    f = Fake(tmp_path)
    stack_answers(f)
    f.answer("batch_describe-jobs", job_json("SUCCEEDED"))
    r = cloud_fetch(f, fetch_repo(tmp_path))
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["exit_code_saved"] is True
