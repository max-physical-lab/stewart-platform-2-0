"""tools/cloud.py (the cloud tier, by hand) with a fake `aws` on PATH: the bundle is built for real from a temp git repo (zstd and git
on this Mac), every AWS call is recorded and answered from files the test writes. Proves: bundle naming and dedup (an existing key
is not uploaded again), the submit payload (vCPUs, memory in MiB, 3 attempts with the spot-reclaim retry, the 6 h cap, the env the
job reads), the job script's uploads and exit code, status parsing, the fetch layout, and the refusals (limits, a non-UUID id, an
output outside the checkout). No real AWS is reached."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

import cloud_bundle as bundle  # pyright: ignore[reportMissingImports]  (tools/ is on sys.path above)

JOB = "0f1e2d3c-4b5a-4968-8777-665544332211"
OUTPUTS = [
    {"OutputKey": "BucketName", "OutputValue": "max-physical-lab-cloud-test"},
    {"OutputKey": "JobQueue", "OutputValue": "mpl-cloud"},
    {"OutputKey": "JobDefinition", "OutputValue": "mpl-cloud"},
    {"OutputKey": "ComputeEnvironment", "OutputValue": "ce"},
]
FAKE_AWS = """#!/bin/sh
# fake aws: records its argv (one record per call, args one per line) and answers from $FAKE_AWS_DIR/<service>_<op>.out / .rc
[ "$1" = --region ] && shift 2
{ for a in "$@"; do printf '%s\\n' "$a"; done; echo '<<END>>'; } >> "$FAKE_AWS_LOG"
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
        self.bin = tmp / "bin"
        self.bin.mkdir()
        (self.bin / "aws").write_text(FAKE_AWS)
        (self.bin / "aws").chmod(0o755)
        self.answer("cloudformation_describe-stacks", json.dumps(OUTPUTS))
        self.answer("batch_submit-job", json.dumps({"jobId": JOB, "jobName": "mpl-test"}))
        self.answer("batch_describe-jobs", json.dumps({"jobs": [JOB_DESCRIBED]}))
        self.env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_AWS_DIR": str(self.dir), "FAKE_AWS_LOG": str(self.log)}

    def answer(self, key: str, text: str, rc: int | None = None) -> None:
        (self.dir / f"{key}.out").write_text(text)
        if rc is not None:
            (self.dir / f"{key}.rc").write_text(str(rc))

    def calls(self) -> list[list[str]]:
        recs = self.log.read_text().split("<<END>>\n")
        return [r.splitlines() for r in recs if r.strip()]

    def find(self, *prefix: str) -> list[list[str]]:
        return [c for c in self.calls() if c[: len(prefix)] == list(prefix)]


JOB_DESCRIBED = {
    "jobId": JOB,
    "jobName": "mpl-test",
    "status": "SUCCEEDED",
    "statusReason": "Essential container in task exited",
    "startedAt": 1_000_000,
    "stoppedAt": 1_901_500,
    "container": {"exitCode": 0, "logStreamName": "mpl/default/abc"},
    "attempts": [{"container": {"exitCode": 0}}],
}


def cloud_run(f: Fake, repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**f.env, "SP2_CLOUD_REPO": str(repo)}
    return subprocess.run([sys.executable, str(TOOLS / "cloud.py"), *args], env=env, capture_output=True, text=True, timeout=120)


def make_repo(tmp: Path) -> Path:
    repo = tmp / "checkout"
    repo.mkdir()
    git = ["git", "-C", str(repo)]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run([*git, "config", "user.email", "t@example.invalid"], check=True)
    subprocess.run([*git, "config", "user.name", "t"], check=True)
    (repo / "src.txt").write_text("tracked\n")
    subprocess.run([*git, "add", "src.txt"], check=True)
    subprocess.run([*git, "commit", "-qm", "init"], check=True)
    (repo / "web" / "assets").mkdir(parents=True)
    (repo / "web" / "assets" / "built.bin").write_bytes(b"\x01\x02" * 64)  # gitignored in the real checkout; here untracked
    return repo


def test_digest_and_key_name_the_code_and_the_products(tmp_path):
    repo = make_repo(tmp_path)
    d1 = bundle.assets_digest(repo)
    assert len(d1) == 16 and d1 != "none"
    assert bundle.assets_digest(tmp_path / "nowhere") == "none"
    (repo / "web" / "assets" / "built.bin").write_bytes(b"\x03")
    assert bundle.assets_digest(repo) != d1  # a changed product is a new bundle
    assert bundle.bundle_key("a" * 40, d1) == f"bundles/{'a' * 40}-{d1}.tar.zst"


def test_outputs_stay_inside_the_checkout():
    assert bundle.normalize_output("design/out/x/") == "design/out/x"
    for bad in ("/etc/passwd", "../x", ".", "a/../../b"):
        with pytest.raises(ValueError):
            bundle.normalize_output(bad)


def test_bundle_is_head_plus_the_built_products(tmp_path):
    repo = make_repo(tmp_path)
    out = tmp_path / "b.tar.zst"
    bundle.build_bundle(repo, out)
    listing = subprocess.run(f"zstd -dc '{out}' | tar -tf -", shell=True, capture_output=True, text=True, check=True).stdout.split()
    assert "src.txt" in listing and "web/assets/built.bin" in listing
    assert not list(tmp_path.glob("*.tmp.tar"))


def test_job_script_runs_the_command_and_returns_its_outputs_and_exit_code():
    s = bundle.job_script(["uv", "run", "pytest", "-n", "30"], ["design/out/x", "design/out/y dir"])
    assert "uv sync --frozen" in s and "uv run pytest -n 30" in s
    assert "'design/out/y dir'" in s  # quoted, not split
    assert '"$base/out/"design/out/x' in s
    assert 'printf \'%s\\n\' "$rc" | aws s3 cp - "$base/exit_code"' in s
    assert s.rstrip().endswith('exit "$rc"')


def test_submit_uploads_a_new_bundle_and_submits_with_the_limits(tmp_path):
    f = Fake(tmp_path)
    repo = make_repo(tmp_path)
    f.answer("s3api_head-object", "", rc=254)  # not there yet
    r = cloud_run(f, repo, "submit", "--vcpus", "32", "--mem-gb", "56", "-o", "design/out/x", "--", "uv", "run", "pytest", "-n", "30")
    assert r.returncode == 0, r.stderr
    uploads = f.find("s3", "cp")
    assert any("bundles/" in " ".join(u) for u in uploads), uploads
    submit = f.find("batch", "submit-job")
    assert len(submit) == 1
    payload = json.loads(submit[0][submit[0].index("--cli-input-json") + 1])
    ov = payload["containerOverrides"]
    assert {"type": "VCPU", "value": "32"} in ov["resourceRequirements"]
    assert {"type": "MEMORY", "value": str(56 * 1024)} in ov["resourceRequirements"]
    assert payload["retryStrategy"]["attempts"] == 3
    assert {"action": "RETRY", "onStatusReason": "Host EC2*"} in payload["retryStrategy"]["evaluateOnExit"]
    assert payload["timeout"] == {"attemptDurationSeconds": 3600}  # the default cap
    assert payload["jobQueue"] == "mpl-cloud" and payload["tags"] == {"lab": "max-physical-lab"}
    assert {"name": "CLOUD_BUCKET", "value": "max-physical-lab-cloud-test"} in ov["environment"]
    assert ov["command"][:2] == ["sh", "-c"] and "design/out/x" in ov["command"][2]
    assert json.loads(r.stdout)["bundle_uploaded"] is True


def test_submit_timeout_is_overridable_and_bounded(tmp_path):
    f = Fake(tmp_path)
    repo = make_repo(tmp_path)
    f.answer("s3api_head-object", "{}", rc=0)
    assert cloud_run(f, repo, "submit", "--timeout-s", "7200", "--", "true").returncode == 0
    sub = f.find("batch", "submit-job")[-1]
    payload = json.loads(sub[sub.index("--cli-input-json") + 1])
    assert payload["timeout"] == {"attemptDurationSeconds": 7200}
    assert cloud_run(f, repo, "submit", "--timeout-s", "999999", "--", "true").returncode == 1


def test_submit_reuses_an_existing_bundle(tmp_path):
    f = Fake(tmp_path)
    repo = make_repo(tmp_path)
    f.answer("s3api_head-object", "{}", rc=0)  # the key exists: the same code and products
    r = cloud_run(f, repo, "submit", "--", "true")
    assert r.returncode == 0, r.stderr
    assert not any("bundles/" in " ".join(c) for c in f.find("s3", "cp")), "an existing bundle must not be uploaded again"
    assert json.loads(r.stdout)["bundle_uploaded"] is False


def test_submit_refuses_out_of_limit_and_empty_commands(tmp_path):
    f = Fake(tmp_path)
    repo = make_repo(tmp_path)
    assert cloud_run(f, repo, "submit", "--vcpus", "64", "--", "true").returncode == 1
    assert cloud_run(f, repo, "submit", "--mem-gb", "200", "--", "true").returncode == 1
    assert cloud_run(f, repo, "submit", "--").returncode == 1
    assert cloud_run(f, repo, "submit", "-o", "../escape", "--", "true").returncode == 1
    assert f.find("batch", "submit-job") == []


def test_status_summarizes_the_job_and_refuses_a_bad_id(tmp_path):
    f = Fake(tmp_path)
    repo = make_repo(tmp_path)
    r = cloud_run(f, repo, "status", JOB)
    assert r.returncode == 0, r.stderr
    s = json.loads(r.stdout)
    assert s == {
        "id": JOB,
        "name": "mpl-test",
        "status": "SUCCEEDED",
        "reason": "Essential container in task exited",
        "attempts": 1,
        "exit_code": 0,
        "log_stream": "mpl/default/abc",
        "wall_s": 901.5,
    }
    assert cloud_run(f, repo, "status", "../../etc").returncode == 1


def test_fetch_lands_outputs_under_the_job_and_keeps_the_exit_code(tmp_path):
    f = Fake(tmp_path)
    repo = make_repo(tmp_path)
    r = cloud_run(f, repo, "fetch", JOB)
    assert r.returncode == 0, r.stderr
    dest = repo / "design" / "out" / "cloud" / JOB
    assert dest.is_dir()
    (sync,) = f.find("s3", "sync")
    assert sync[2:4] == [f"s3://max-physical-lab-cloud-test/runs/{JOB}/out/", str(dest)]
    (code,) = [c for c in f.find("s3", "cp") if any(f"runs/{JOB}/exit_code" in a for a in c)]
    assert str(dest / "exit_code") in code
    assert cloud_run(f, repo, "fetch", "..").returncode == 1


def test_cancel_terminates_a_running_job_and_cancels_a_queued_one(tmp_path):
    f = Fake(tmp_path)
    repo = make_repo(tmp_path)
    running = {**JOB_DESCRIBED, "status": "RUNNING"}
    f.answer("batch_describe-jobs", json.dumps({"jobs": [running]}))
    assert cloud_run(f, repo, "cancel", JOB).returncode == 0
    assert f.find("batch", "terminate-job") and not f.find("batch", "cancel-job")
    f.answer("batch_describe-jobs", json.dumps({"jobs": [{**JOB_DESCRIBED, "status": "RUNNABLE"}]}))
    assert cloud_run(f, repo, "cancel", JOB).returncode == 0
    assert f.find("batch", "cancel-job")


def test_labctl_cloud_is_the_front_door_to_cloud_py(tmp_path):
    env = {**os.environ, "PATH": os.environ["PATH"]}
    r = subprocess.run([sys.executable, str(TOOLS / "labctl.py"), "cloud", "fetch", "../x"], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 1 and "not a Batch job id" in r.stderr


def test_a_job_missing_a_declared_output_ends_failed_not_zero(tmp_path):
    """The job script runs for real under sh with fake zstd, uv, uvx and aws on PATH (the script's /work is a temp dir). The command writes one
    of two declared outputs: the missing one used to pass (exit_code 0, fetch OK). It must end with a nonzero exit_code."""
    fake = tmp_path / "bin"
    fake.mkdir()
    log = tmp_path / "aws.log"
    exit_file = tmp_path / "exit_code"
    (fake / "zstd").write_text("#!/bin/sh\ntar -cf - -T /dev/null\n")
    (fake / "uv").write_text("#!/bin/sh\nexit 0\n")
    (fake / "uvx").write_text('#!/bin/sh\nshift 3\nexec "$@"\n')  # uvx --quiet --from PKG aws …: the rest is the (fake) aws
    (fake / "aws").write_text(f'#!/bin/sh\nif [ "$*" != "${{*#*exit_code}}" ]; then cat > "{exit_file}"; else echo "$*" >> "{log}"; fi\nexit 0\n')
    for f in fake.iterdir():
        f.chmod(0o755)
    work = tmp_path / "work"
    script = bundle.job_script(["touch", "present.txt"], ["present.txt", "missing.txt"]).replace("/work", str(work))
    env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}", "CLOUD_BUCKET": "bucket", "CLOUD_BUNDLE": "bundles/x.tar.zst", "AWS_BATCH_JOB_ID": "job-1"}
    r = subprocess.run(["sh", "-c", script], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode != 0, (r.returncode, r.stderr)
    assert exit_file.read_text().strip() != "0", exit_file.read_text()
    assert "missing.txt" in r.stderr
