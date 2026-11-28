"""The private hwc (max-physical-lab/hw-console) reaches the lane box without a credential: the caller ships each rev uv.lock
pins as a git bundle (tools/cloud-hwc.sh), the box keeps them in ~/hwc.git and the job's git (uv's fetch) reads the GitHub URL
from there (tools/cloud-job.sh `hwc_env`, url.<file>.insteadOf). A checkout pinning a rev the box lacks is refused at submit
(exit 78, naming the rev), not left to hang on a credential prompt. No network: a scratch hw-console repo stands in."""

import subprocess
from pathlib import Path

from tests.test_cloud_job import Home

TOOLS = Path(__file__).resolve().parent.parent / "tools"
URL = "https://github.com/max-physical-lab/hw-console"


def _hwc_repo(tmp: Path, n: int = 2) -> tuple[Path, list[str]]:
    """A scratch hw-console clone with n commits; returns it and the commits, oldest first."""
    repo = tmp / "lab" / "hw-console"
    repo.mkdir(parents=True)
    g = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*g, "init", "-q"], check=True)
    revs = []
    for i in range(n):
        (repo / "f.txt").write_text(f"{i}\n")
        subprocess.run([*g, "add", "f.txt"], check=True)
        subprocess.run([*g, "commit", "-q", "-m", f"c{i}"], check=True)
        revs.append(subprocess.run([*g, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip())
    return repo, revs


def _lock(*revs: str) -> str:
    return "version = 1\n" + "".join(f'[[package]]\nname = "hwc"\nsource = {{ git = "{URL}?rev={r}#{r}" }}\n' for r in revs)


def _caller(tmp: Path, h: Home, repo: Path, script: str) -> subprocess.CompletedProcess:
    """Runs `script` in bash with tools/cloud-hwc.sh sourced; ssh_ runs its command in the box's (scratch) HOME."""
    prelude = f'''set -eu
box=box tmp={tmp} top={tmp}
ssh_() {{ shift; (cd "{h.home}" && HOME="{h.home}" sh -c "$1"); }}
. "{TOOLS / "cloud-hwc.sh"}"
'''
    flock = h.home / ".local" / "bin" / "flock"  # (job.sh takes ~/git.lock with flock(1): Linux only; one caller here)
    flock.write_text("#!/bin/sh\nexit 0\n")
    flock.chmod(0o755)
    env = h.env | {"SP2_HWC_REPO": str(repo), "CLOUD_STATE": str(tmp / "state")}
    return subprocess.run(["bash", "-c", prelude + script], env=env, capture_output=True, text=True, timeout=60)


def test_submit_refuses_a_pinned_rev_the_box_lacks(tmp_path):
    h = Home(tmp_path)
    rev = "ab" * 20
    (h.home / "jobs" / "j1" / "uv.lock").write_text(_lock(rev))
    r = h.job("submit", "j1", "1", "echo hi")
    assert r.returncode == 78 and f"hw-console {rev} (pinned by uv.lock) is not in ~/hwc.git" in r.stderr and "SUBMITTED" not in r.stdout
    assert not (h.home / "jobs" / "j1.started").exists()  # nothing was queued


def test_a_checkout_without_hwc_is_not_refused(tmp_path):
    h = Home(tmp_path)
    (h.home / "jobs" / "j1" / "uv.lock").write_text('version = 1\n[[package]]\nname = "numpy"\n')
    assert h.job("submit", "j1", "1", "echo hi").stdout.strip() == "SUBMITTED"
    assert h.wait_exit() == "EXIT 0"


def test_revs_are_read_from_the_lock_and_the_probe_names_those_the_box_lacks(tmp_path):
    h = Home(tmp_path)
    repo, (old, new) = _hwc_repo(tmp_path)
    lock = tmp_path / "uv.lock"
    lock.write_text(_lock(new, old) + f'deps = [{{ name = "hwc", git = "{URL}?rev={new}" }}]\n')
    r = _caller(tmp_path, h, repo, f'hwc_revs {lock}; echo ---; ssh_ box "$(hwc_probe {old} {new})"')
    revs, probe = r.stdout.split("---\n")
    assert revs.split() == sorted([old, new]), r.stderr
    assert probe.split() == [f"NEED-HWC-{old}", f"NEED-HWC-{new}"]  # (no ~/hwc.git yet: both)
    assert _caller(tmp_path, h, repo, "hwc_probe").stdout == ""  # (no pins: nothing for the box to run)


def test_shipped_revs_pass_the_check_and_the_job_reads_hwc_from_the_box(tmp_path):
    h = Home(tmp_path)
    repo, (old, new) = _hwc_repo(tmp_path)
    refs_before = subprocess.run(["git", "-C", str(repo), "for-each-ref"], capture_output=True, text=True).stdout
    r = _caller(tmp_path, h, repo, f'hwc_ship j1 {old} {new}; ssh_ box "$(hwc_probe {old} {new})"; echo done')
    assert r.returncode == 0 and r.stdout.strip() == "done", r.stderr  # (the probe needs neither any more)
    assert subprocess.run(["git", "-C", str(repo), "for-each-ref"], capture_output=True, text=True).stdout == refs_before  # the clone is untouched
    assert not list(h.home.glob("hwc-*.bundle"))  # (the box removes what it fetched)
    head = subprocess.run(["git", "-C", str(h.home / "hwc.git"), "symbolic-ref", "HEAD"], capture_output=True, text=True).stdout.strip()
    assert head == f"refs/heads/pin-{new}"  # (uv fetches HEAD as well as refs/heads/*: it must resolve)
    (h.home / "jobs" / "j1" / "uv.lock").write_text(_lock(old, new))
    # the job's git (as uv's fetch would) sees both revs behind the GitHub URL, from ~/hwc.git
    cmd = f"git ls-remote {URL} > ls.txt; git init -q && git fetch -q {URL} {old} && git cat-file -t {old} > t.txt"
    assert h.job("submit", "j1", "1", cmd).stdout.strip() == "SUBMITTED"
    assert h.wait_exit() == "EXIT 0", (h.home / "jobs" / "j1.log").read_text()
    ls = (h.home / "jobs" / "j1" / "ls.txt").read_text()
    assert f"{old}\trefs/heads/pin-{old}" in ls and f"{new}\tHEAD" in ls
    assert (h.home / "jobs" / "j1" / "t.txt").read_text().strip() == "commit"


def test_a_bundle_is_made_once_per_rev(tmp_path):
    h = Home(tmp_path)
    repo, (_, rev) = _hwc_repo(tmp_path)
    r = _caller(tmp_path, h, repo, f"a=$(hwc_bundle {rev}); touch -t 200001010000 $a; b=$(hwc_bundle {rev}); [ $a = $b ]; ls -l $b")
    assert r.returncode == 0 and " 2000 " in r.stdout, r.stdout + r.stderr  # (the cached bundle, not a new one)
    assert _caller(tmp_path, h, repo, f"hwc_bundle {'cd' * 20}").returncode != 0  # a rev the clone and its origin lack: no bundle
