"""tools/lane-remote.sh: what runs here instead of the AWS box, and the day's budget guard.
No AWS call: SP2_CLOUD_STATE is a scratch dir with a fresh `alive` and a `lane` file (the box
'answers' from the cache), so the policy runs before anything would be shipped."""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
REMOTE = ROOT / "tools" / "lane-remote.sh"


def run(tmp: Path, *cmd: str, env_extra: dict | None = None) -> tuple[int, str, str]:
    """lane-remote.sh <fallback file> 1 <cmd…>: (exit, fallback reason, stderr)."""
    state = tmp / "state"
    state.mkdir(exist_ok=True)
    (state / "lane").write_text("i-test 192.0.2.1\n")
    (state / "alive").touch()
    fb = tmp / "fb"
    fb.write_text("")
    e = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")} | {"SP2_CLOUD_STATE": str(state)}
    e |= env_extra or {}
    r = subprocess.run(["bash", str(REMOTE), str(fb), "1", *cmd], env=e, capture_output=True, text=True, cwd=ROOT)
    return r.returncode, fb.read_text().strip(), r.stderr


@pytest.mark.parametrize("cmd", [
    ["uv", "run", "python", "-m", "host.perf"],
    ["uv", "run", "python", "-m", "space.bench"],
    ["uv", "run", "pytest", "-m", "pinned", "tests/x.py"],
    ["uv", "run", "pytest", "-m", "slow and pinned"],
    ["uv", "run", "python", "-m", "host.server", "8710"],
])
def test_timing_serving_and_pinned_commands_stay_here(tmp_path, cmd):
    code, reason, _ = run(tmp_path, *cmd)
    assert code == 0 and reason, (code, reason)


def test_a_test_file_marked_pinned_stays_here(tmp_path):
    pinned = next((f for f in sorted((ROOT / "tests").glob("test_*.py")) if "mark.pinned" in f.read_text()), None)
    if pinned is None:
        pytest.skip("no test file is marked pinned")
    code, reason, _ = run(tmp_path, "uv", "run", "pytest", "-q", str(pinned.relative_to(ROOT)))
    assert code == 0 and "pinned" in reason


def test_the_day_budget_refuses_a_boot(tmp_path):
    """Spend past the budget (a high rate stands for a long day) and cloud_budget_ok says no."""
    state = tmp_path / "state"
    state.mkdir()
    now = int(time.time())
    (state / "ledger").write_text(f"i-old {now - 300} 0 {now}\n")
    r = subprocess.run(["bash", "-c", f'. "{ROOT}/tools/cloud-lib.sh"; cloud_budget_ok'], capture_output=True, text=True,
                       env={**os.environ, "SP2_CLOUD_STATE": str(state), "CLOUD_RATE": "1000"})
    assert r.returncode == 1 and "budget" in r.stderr


def test_a_small_ledger_passes(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    now = int(time.time())
    (state / "ledger").write_text(f"i-old {now - 600} {now - 60} {now}\n")
    r = subprocess.run(["bash", "-c", f'. "{ROOT}/tools/cloud-lib.sh"; cloud_budget_ok && cloud_spent'],
                       capture_output=True, text=True, env={**os.environ, "SP2_CLOUD_STATE": str(state)})
    assert r.returncode == 0 and float(r.stdout) < 0.2


# --- the forward itself, against a fake box: `ssh`, `aws` and `curl` on PATH answer the way the box does ---

FAKE_SSH = r'''#!/bin/bash
cmd=${@: -1}
echo "$cmd" >> "$FAKE_DIR/log"
count() { n=$(( $(cat "$FAKE_DIR/n.$1" 2>/dev/null || echo 0) + 1 )); echo $n > "$FAKE_DIR/n.$1"; }
case $cmd in
  nproc) if [ -e "$FAKE_DIR/ready" ] || [ -z "${FAKE_BOOT:-}" ]; then echo 8; else exit 255; fi ;;
  *HAVE-CODE*) cat > /dev/null; [ -z "${FAKE_SHIP_FAIL:-}" ] || { sleep "$FAKE_SHIP_FAIL"; touch "$FAKE_DIR/shipdone"; exit 1; }
    echo HAVE-CODE; echo HAVE-ASSETS ;;
  *"-- run "*) cat > /dev/null; count run; eval "${FAKE_RUN_HOOK:-:}"; echo "job output"; exit "${FAKE_RUN_EXIT:-0}" ;;
  *"-- status "*) cat > /dev/null; s=$(head -1 "$FAKE_DIR/status"); [ "$(wc -l < "$FAKE_DIR/status")" -le 1 ] || sed -i.bak 1d "$FAKE_DIR/status"; echo "$s" ;;
  *"-- back "*) cat > /dev/null; count back
    [ "$(cat "$FAKE_DIR/n.back")" -gt "${FAKE_BACK_FAIL:-0}" ] || exit 255
    tar -C "$FAKE_DIR/back" -cf - . ;;
  *) cat > /dev/null ;;
esac
'''
FAKE_AWS = r'''#!/bin/bash
case "$*" in
  *describe-instances*) printf 'i-test\t192.0.2.1\t%s\n' "$FAKE_LAUNCH" ;;
esac
'''


def git(repo: Path, *a: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True)


class Box:
    """A scratch checkout, a fake HOME with a key, fake ssh/aws/curl, and the cloud state dir."""

    def __init__(self, tmp: Path, *, alive: bool = True):
        self.tmp = tmp
        self.repo = tmp / "repo"
        self.repo.mkdir()
        self.fake = tmp / "fake"
        (self.fake / "back").mkdir(parents=True)
        (self.fake / "back" / ".sp2-mark").write_text("")
        (self.fake / "status").write_text("NOTSTARTED\n")
        (tmp / "home" / ".secrets").mkdir(parents=True)
        (tmp / "home" / ".secrets" / "sp2-cloud.pem").write_text("k")
        bin_ = tmp / "bin"
        bin_.mkdir()
        for name, body in (("ssh", FAKE_SSH), ("aws", FAKE_AWS), ("curl", "#!/bin/sh\necho 198.51.100.7\n")):
            (bin_ / name).write_text(body)
            (bin_ / name).chmod(0o755)
        self.state = tmp / "state"
        self.state.mkdir()
        (self.state / "lane").write_text("i-test 192.0.2.1\n")
        if alive:
            (self.state / "alive").touch()
        self.fb = tmp / "fb"
        self.fb.write_text("")
        git(self.repo, "init", "-q")
        (self.repo / "a.txt").write_text("a\n")
        git(self.repo, "add", "a.txt")
        git(self.repo, "commit", "-qm", "a")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("SP2_", "FAKE_"))} | {
            "HOME": str(tmp / "home"), "PATH": f"{bin_}:{os.environ['PATH']}", "TMPDIR": str(tmp),
            "SP2_CLOUD_STATE": str(self.state), "FAKE_DIR": str(self.fake), "SP2_LANE_POLL": "1",
            "FAKE_LAUNCH": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - 3600)),
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}

    def popen(self, *cmd: str, **env) -> subprocess.Popen:
        return subprocess.Popen(["bash", str(REMOTE), str(self.fb), "1", *cmd], env=self.env | env, cwd=self.repo,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def run(self, *cmd: str, **env) -> tuple[int, str, str]:
        r = self.popen(*cmd, **env)
        _, err = r.communicate(timeout=60)
        return r.returncode, self.fb.read_text().strip(), err

    def count(self, what: str) -> int:
        p = self.fake / f"n.{what}"
        return int(p.read_text()) if p.exists() else 0

    def put_back(self, name: str, text: str) -> None:
        (self.fake / "back" / name).write_text(text)

    def with_tests(self) -> None:
        shutil.copytree(ROOT / "tests", self.repo / "tests", ignore=shutil.ignore_patterns("__pycache__", "*.mjs"))


def test_a_forward_runs_on_the_box_and_copies_back(tmp_path):
    b = Box(tmp_path)
    b.put_back("out.txt", "from the box\n")
    code, reason, err = b.run("echo", "hi")
    assert (code, reason) == (0, ""), err
    assert (b.repo / "out.txt").read_text() == "from the box\n"
    assert b.count("run") == 1 and not (b.repo / ".sp2-mark").exists()


def test_the_jobs_own_exit_status_comes_back(tmp_path):
    b = Box(tmp_path)
    code, reason, _ = b.run("echo", FAKE_RUN_EXIT="3")
    assert (code, reason) == (3, "") and b.count("run") == 1


def test_a_dropped_ssh_asks_the_box_how_the_job_ended(tmp_path):
    """255 is ssh's or the job's own: the box's exit file says. A job that ended with 7 ended with 7."""
    b = Box(tmp_path)
    (b.fake / "status").write_text("EXIT 7\n")
    code, reason, _ = b.run("echo", FAKE_RUN_EXIT="255")
    assert (code, reason) == (7, "") and b.count("run") == 1


def test_a_job_still_running_after_a_drop_is_waited_for_not_rerun(tmp_path):
    b = Box(tmp_path)
    (b.fake / "status").write_text("RUNNING\nRUNNING\nEXIT 0\n")
    code, reason, _ = b.run("echo", FAKE_RUN_EXIT="255")
    assert (code, reason) == (0, "") and b.count("run") == 1


@pytest.mark.parametrize("status", ["NOTSTARTED", "UNREACHABLE"])
def test_a_job_that_never_started_runs_here(tmp_path, status):
    b = Box(tmp_path)
    (b.fake / "status").write_text(f"{status}\n")
    code, reason, _ = b.run("echo", FAKE_RUN_EXIT="255")
    assert code == 0 and "ssh to the box failed" in reason


def test_a_copy_back_is_tried_three_times(tmp_path):
    b = Box(tmp_path)
    b.put_back("out.txt", "x")
    code, reason, err = b.run("echo", FAKE_BACK_FAIL="2")
    assert (code, reason) == (0, "") and b.count("back") == 3 and (b.repo / "out.txt").exists(), err


def test_a_copy_back_that_always_fails_fails_the_job_but_never_reruns_it_here(tmp_path):
    b = Box(tmp_path)
    code, reason, err = b.run("echo", FAKE_BACK_FAIL="9")
    assert code == 1 and reason == "" and b.count("back") == 3 and b.count("run") == 1, err
    assert "3 times" in err


def test_copy_back_does_not_overwrite_what_changed_here_since_the_ship(tmp_path):
    b = Box(tmp_path)
    (b.repo / "mine.txt").write_text("mine\n")  # untracked, edited "after the ship": its mtime is ahead of it
    os.utime(b.repo / "mine.txt", (time.time() + 100, time.time() + 100))
    (b.repo / "old.txt").write_text("old\n")  # untouched since long before: the job's copy wins
    os.utime(b.repo / "old.txt", (1_000_000_000, 1_000_000_000))
    for n in ("mine.txt", "old.txt", "new.txt"):
        b.put_back(n, "from the box\n")
    code, _, err = b.run("echo")
    assert code == 0, err
    assert (b.repo / "mine.txt").read_text() == "mine\n" and "mine.txt changed here" in err
    assert next((b.repo / "design/out/cloud").glob("work-*/mine.txt")).read_text() == "from the box\n"
    assert (b.repo / "old.txt").read_text() == "from the box\n" and (b.repo / "new.txt").read_text() == "from the box\n"


def test_copy_back_keeps_a_tracked_file_edited_here_during_the_job_whatever_its_mtime(tmp_path):
    b = Box(tmp_path)
    hook = f"echo edited > {b.repo}/a.txt; touch -t 200001010000 {b.repo}/a.txt"  # the user's edit, mtime put back
    b.put_back("a.txt", "from the box\n")
    code, _, err = b.run("echo", FAKE_RUN_HOOK=hook)
    assert code == 0, err
    assert (b.repo / "a.txt").read_text() == "edited\n" and "a.txt changed here" in err


def test_the_forward_ends_with_the_caller_not_after_it(tmp_path):
    """lane.sh killed while the box was shipping: the forwarder does not hand the job back to a dead caller."""
    b = Box(tmp_path)
    wrapper = subprocess.Popen(["bash", "-c", f"bash {REMOTE} {b.fb} 1 echo >/dev/null 2>&1 & sleep 1; kill -9 $$"],
                               env=b.env | {"FAKE_SHIP_FAIL": "3"}, cwd=b.repo)
    wrapper.wait(10)
    until = time.monotonic() + 15
    while not (b.fake / "shipdone").exists():
        assert time.monotonic() < until, "the ship never ran"
        time.sleep(0.1)
    time.sleep(1.5)
    assert b.fb.read_text() == ""


@pytest.mark.parametrize(("launch_age", "lock", "waits"), [(3600, True, True), (30, False, True), (3600, False, False)])
def test_a_box_that_is_booting_is_waited_for_not_bypassed(tmp_path, launch_age, lock, waits):
    """The instance exists but sshd does not answer yet: a boot holds boot.lock, or it is under 3 min old."""
    b = Box(tmp_path, alive=False)
    env = {"FAKE_BOOT": "1", "FAKE_LAUNCH": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - launch_age))}
    holder = subprocess.Popen(["lockf", "-k", str(b.state / "boot.lock"), "sleep", "4"]) if lock else None
    time.sleep(0.3)
    p = b.popen("echo", **env)
    time.sleep(2.5)
    (b.fake / "ready").touch()
    _, err = p.communicate(timeout=60)
    if holder:
        holder.wait()
    if waits:
        assert p.returncode == 0 and b.fb.read_text() == "" and "waiting for it" in err and b.count("run") == 1, err
    else:
        assert b.fb.read_text().strip() == "no AWS box" and b.count("run") == 0


@pytest.mark.parametrize("cmd", [
    ["uv", "run", "pytest", "tests/test_fwsend_pin.py::test_one"],
    ["uv", "run", "pytest", "-q", "tests/test_catching_nbmeet.py"],
    ["npm", "test"], ["npm", "run", "test"],
    ["uv", "run", "pytest", "-m", ""], ["uv", "run", "pytest", "tests"], ["uv", "run", "pytest", "-q", "-n", "2"],
    ["uv", "run", "pytest", "-m", "not slow", "tests/"],
])
def test_a_pytest_that_may_run_pinned_tests_stays_here(tmp_path, cmd):
    b = Box(tmp_path)
    b.with_tests()
    code, reason, _ = b.run(*cmd)
    assert code == 0 and reason, (code, reason)
    assert b.count("run") == 0


@pytest.mark.parametrize("cmd", [
    ["uv", "run", "pytest", "-q", "tests/test_lane.py::test_usage"],
    ["uv", "run", "pytest", "-m", "not pinned"], ["uv", "run", "pytest", "-m", "not slow and not pinned", "tests"],
])
def test_a_pytest_that_cannot_reach_pinned_tests_goes_to_the_box(tmp_path, cmd):
    b = Box(tmp_path)
    b.with_tests()
    code, reason, err = b.run(*cmd)
    assert code == 0 and reason == "" and b.count("run") == 1, err


def lib(tmp: Path, script: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", f'. "{ROOT}/tools/cloud-lib.sh"; {script}'], capture_output=True, text=True,
                          env={**os.environ, "SP2_CLOUD_STATE": str(tmp)})


def test_a_box_found_gone_closes_its_ledger_line_at_last_seen_plus_the_idle_stop(tmp_path):
    now = int(time.time())
    (tmp_path / "ledger").write_text(f"i-a {now - 4000} 0 {now - 1000}\n")
    (tmp_path / "lane").write_text("i-a 192.0.2.1\n")
    (tmp_path / "alive").touch()
    os.utime(tmp_path / "alive", (now - 900, now - 900))
    assert lib(tmp_path, "cloud_state_clear").returncode == 0
    _, end, seen = (tmp_path / "ledger").read_text().split()[1:]
    assert int(end) == now - 900 + 300 and int(seen) == now - 1000  # not "now": the box idled out 5 min after
    assert not (tmp_path / "lane").exists()


def test_a_gone_box_never_ends_in_the_future(tmp_path):
    now = int(time.time())
    (tmp_path / "ledger").write_text(f"i-a {now - 400} 0 {now - 10}\n")
    (tmp_path / "lane").write_text("i-a 192.0.2.1\n")
    (tmp_path / "alive").touch()
    lib(tmp_path, "cloud_state_clear")
    assert int((tmp_path / "ledger").read_text().split()[2]) <= int(time.time())


def test_concurrent_ledger_edits_lose_nothing(tmp_path):
    now = int(time.time())
    (tmp_path / "ledger").write_text("".join(f"i-{k} {now - 100} 0 {now - 100}\n" for k in range(6)))
    script = "for k in 0 1 2 3 4 5; do for r in 1 2 3 4; do (ledger_seen i-$k; ledger_open i-new$k$r) & done; done; wait"
    assert lib(tmp_path, script).returncode == 0
    rows = [ln.split() for ln in (tmp_path / "ledger").read_text().splitlines()]
    assert len(rows) == 6 + 24 and all(len(r) == 4 for r in rows)
    assert all(int(r[3]) >= now - 1 for r in rows if r[0][2:].isdigit())


def test_cloud_run_without_a_key_exits_69_the_no_box_status_test_changed_retries_on(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "a").write_text("a")
    git(repo, "add", "a")
    git(repo, "commit", "-qm", "a")
    e = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")} | {"HOME": str(home), "SP2_CLOUD_STATE": str(tmp_path / "st")}
    r = subprocess.run(["bash", str(ROOT / "tools" / "cloud-run.sh"), "--up", "@work", "true"], env=e, cwd=repo,
                       capture_output=True, text=True)
    assert r.returncode == 69, r.stderr
