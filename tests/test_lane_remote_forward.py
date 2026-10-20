"""tools/lane-remote.sh forwarding a job to the box: status and exit, a dropped ssh, the copy back, the forward's own lifetime,
and which pytest runs stay here or go to the box (against lane_remote_box.py)."""

import os
import signal
import subprocess
import time

import pytest
from lane_remote_box import REMOTE, Box

LANE = REMOTE.parent / "lane.sh"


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


def test_a_lost_ssh_does_not_end_the_job_its_s3_copies_carry_on(tmp_path):
    """Detached job: a dying ssh changes nothing; the follower reads the S3 log and status.json, the results come from S3."""
    b = Box(tmp_path)
    b.put_back("out.txt", "from the box\n")
    code, reason, err = b.run("echo", FAKE_RUN_EXIT="7", FAKE_POLL_FAIL="99")  # every poll over ssh fails
    assert (code, reason) == (7, ""), err
    assert b.count("run") == 1 and b.count("back") == 0 and (b.repo / "out.txt").read_text() == "from the box\n"
    assert "lost the ssh to the box" in err and "job ended while the ssh was down" in err


def test_a_job_still_running_after_a_drop_is_followed_not_rerun(tmp_path):
    """A box that cannot publish to S3: after the drop the follower keeps polling ssh until the job ends."""
    b = Box(tmp_path)
    (b.fake / "status").write_text("RUNNING\nRUNNING\nEXIT 0\n")
    code, reason, err = b.run("echo", FAKE_POLL_FAIL="2", FAKE_NO_PUBLISH="1", SP2_FOLLOW_POLL="0.2")
    assert (code, reason) == (0, "") and b.count("run") == 1 and b.count("poll") >= 5, err
    assert "the ssh to the box is back" in err


def test_the_log_streams_to_the_caller_as_the_job_writes_it(tmp_path):
    b = Box(tmp_path)
    r = b.popen("echo")
    assert "job output" in "".join(r.communicate(timeout=60)) and r.returncode == 0


@pytest.mark.parametrize("status", ["NOTSTARTED", "UNREACHABLE"])
def test_a_job_that_never_started_runs_here(tmp_path, status):
    b = Box(tmp_path)
    (b.fake / "status").write_text(f"{status}\n")
    env = {"FAKE_SUBMIT_FAIL": "1", "SP2_SUBMIT_CHECK_N": "1", "SP2_SUBMIT_CHECK_S": "0"} | ({"FAKE_STATUS_FAIL": "1"} if status == "UNREACHABLE" else {})
    code, reason, _ = b.run("echo", **env)
    assert code == 0 and "could not start the job on the box" in reason and b.count("run") == 0


def test_a_submit_whose_answer_was_lost_is_followed_when_the_job_did_start(tmp_path):
    b = Box(tmp_path)
    (b.fake / "status").write_text("EXIT 0\n")  # the submit's answer fails; the box says EXIT 0: it ran
    assert b.run("echo", FAKE_SUBMIT_FAIL="1")[:2] == (0, "")


def test_a_copy_back_is_tried_three_times(tmp_path):
    b = Box(tmp_path)
    b.put_back("out.txt", "x")
    code, reason, err = b.run("echo", FAKE_BACK_FAIL="2", FAKE_NO_PUBLISH="1")  # (no S3 results: the ssh tar is the way)
    assert (code, reason) == (0, "") and b.count("back") == 3 and (b.repo / "out.txt").exists(), err


def test_results_come_from_s3_when_the_ssh_tar_would_fail(tmp_path):
    b = Box(tmp_path)
    b.put_back("out.txt", "x")
    code, reason, err = b.run("echo", FAKE_BACK_FAIL="9")
    assert (code, reason) == (0, "") and b.count("back") == 0 and (b.repo / "out.txt").read_text() == "x", err


def test_s3_results_that_cannot_be_fetched_fall_back_to_the_ssh_tar(tmp_path):
    b = Box(tmp_path)
    b.put_back("out.txt", "x")
    code, reason, err = b.run("echo", FAKE_S3_FAIL="1")
    assert (code, reason) == (0, "") and b.count("back") == 1 and (b.repo / "out.txt").read_text() == "x", err


def test_a_copy_back_that_always_fails_fails_the_job_but_never_reruns_it_here(tmp_path):
    b = Box(tmp_path)
    code, reason, err = b.run("echo", FAKE_BACK_FAIL="9", FAKE_NO_PUBLISH="1")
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


def _until(cond, seconds=30):
    end = time.monotonic() + seconds
    while not cond():
        assert time.monotonic() < end, "never happened"
        time.sleep(0.05)


@pytest.mark.parametrize(("launch_age", "lock", "waits"), [(3600, True, True), (30, False, True), (3600, False, False)])
def test_a_box_that_is_booting_is_waited_for_not_bypassed(tmp_path, launch_age, lock, waits):
    """The instance exists but sshd does not answer yet: a boot holds boot.lock, or it is under 3 min old."""
    b = Box(tmp_path, alive=False)
    env = {"FAKE_BOOT": "1", "FAKE_LAUNCH": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - launch_age))}
    holder = subprocess.Popen(["lockf", "-k", str(b.state / "boot.lock"), "sleep", "300"], start_new_session=True) if lock else None  # (held till the end)
    _until(lambda: not lock or (b.state / "boot.lock").exists())  # the boot's lock is held before the caller looks
    p = b.popen("echo", **env)
    if waits:  # asked once (the probe: no answer), then again from wait_box, which said "waiting for it" first
        _until(lambda: (b.fake / "log").exists() and (b.fake / "log").read_text().split().count("nproc") >= 2)
    else:  # it gave up on the box: the verdict is written before the box could answer
        _until(lambda: b.fb.exists() and b.fb.read_text().strip() != "")
    (b.fake / "ready").touch()
    _, err = p.communicate(timeout=60)
    if holder:
        os.killpg(holder.pid, signal.SIGKILL)
    if waits:
        assert p.returncode == 0 and b.fb.read_text() == "" and "waiting for it" in err and b.count("run") == 1, err
    else:
        assert b.fb.read_text().strip() == "no AWS box" and b.count("run") == 0


@pytest.mark.parametrize("cmd", [
    ["uv", "run", "pytest", "tests/test_timing_fixture.py::test_one"],
    ["uv", "run", "pytest", "-q", "tests/test_timing_fixture.py"],
    ["npm", "test"], ["npm", "run", "test"],
    ["uv", "run", "pytest", "-m", ""], ["uv", "run", "pytest", "tests"], ["uv", "run", "pytest", "-q", "-n", "2"],
    ["uv", "run", "pytest", "-m", "not slow", "tests/"],
])
def test_a_pytest_that_may_run_timing_tests_stays_here(tmp_path, cmd):
    b = Box(tmp_path)
    b.with_tests()
    code, reason, _ = b.run(*cmd)
    assert code == 0 and reason, (code, reason)
    assert b.count("run") == 0


@pytest.mark.parametrize("cmd", [
    ["uv", "run", "pytest", "-q", "tests/test_lane.py::test_usage"],
    ["uv", "run", "pytest", "-m", "not timing"], ["uv", "run", "pytest", "-m", "not slow and not timing", "tests"],
])
def test_a_pytest_that_cannot_reach_timing_tests_goes_to_the_box(tmp_path, cmd):
    b = Box(tmp_path)
    b.with_tests()
    code, reason, err = b.run(*cmd)
    assert code == 0 and reason == "" and b.count("run") == 1, err


def test_jobs_shipping_the_same_new_assets_upload_them_once(tmp_path):
    """N forwards of one assets hash at once: one tar goes up, the others wait on the lock and then find HAVE-ASSETS."""
    b = Box(tmp_path)
    (b.repo / "web" / "assets").mkdir(parents=True)
    (b.repo / "web" / "assets" / "m.bin").write_text("x" * 1000)
    env = {"FAKE_ASSETS": "1", "FAKE_UPLOAD_SECS": "8", "SP2_SHIP_LEGACY": "1"}  # (long enough that a loaded machine starts the other two forwards inside it)
    ps = [b.popen("echo", **env) for _ in range(3)]
    errs = [p.communicate(timeout=60)[1] for p in ps]
    assert [p.returncode for p in ps] == [0, 0, 0], errs
    assert b.count("upload") == 1 and b.count("run") == 3, errs
    assert sum("waiting for another job's upload of assets" in e for e in errs) == 2, errs


def _fake_main(tmp_path, body):
    """A HOME whose main checkout's tools/lane.sh is `body` plus a copy of the real plat.sh."""
    tools = tmp_path / "mainhome" / "project" / "stewart-platform-2-0" / "tools"
    tools.mkdir(parents=True)
    (tools / "lane.sh").write_text(body)
    return tmp_path / "mainhome", tools


def test_a_stale_lane_sh_hands_over_to_the_main_checkouts_once(tmp_path):
    """A worktree's lane.sh that differs from the main checkout's runs the main one, in the caller's cwd,
    with SP2_LANE_MAIN set so the main one does not hand over again."""
    home, _ = _fake_main(tmp_path, '#!/bin/sh\necho "main $SP2_LANE_MAIN $PWD $*"\n')
    cwd = tmp_path / "caller"
    cwd.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")} | {"HOME": str(home)}
    r = subprocess.run(["sh", str(LANE), "2", "echo", "x"], env=env, cwd=cwd, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and r.stdout.strip() == f"main 1 {cwd.resolve()} 2 echo x", (r.stdout, r.stderr)


@pytest.mark.parametrize("opt_out", ["SP2_LANE_MAIN", "SP2_ON_BOX"])
def test_the_hand_over_is_skipped_when_opted_out(tmp_path, opt_out):
    home, _ = _fake_main(tmp_path, '#!/bin/sh\necho main\n')
    env = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")} | {
        "HOME": str(home), opt_out: "1", "SP2_LOCAL": "1", "SP2_LANE_DIR": str(tmp_path / "lane"),
        "SP2_LANE_OLD": str(tmp_path / "old"), "SP2_LANE_LEGACY": str(tmp_path / "h"), "SP2_LANE_SLOTS": "4", "SP2_LANE_GB": "0.5"}
    r = subprocess.run(["sh", str(LANE), "1", "echo", "ran-here"], env=env, cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and "ran-here" in r.stdout and "main" not in r.stdout.split(), (r.stdout, r.stderr)


def test_an_identical_main_copy_does_not_hand_over(tmp_path):
    """The main checkout's own lane.sh (same bytes) runs itself: no exec, no loop."""
    home, tools = _fake_main(tmp_path, LANE.read_text())
    (tools / "plat.sh").write_text((LANE.parent / "plat.sh").read_text())
    env = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")} | {
        "HOME": str(home), "SP2_LOCAL": "1", "SP2_LANE_DIR": str(tmp_path / "lane"), "SP2_LANE_OLD": str(tmp_path / "old"),
        "SP2_LANE_LEGACY": str(tmp_path / "h"), "SP2_LANE_SLOTS": "4", "SP2_LANE_GB": "0.5"}
    r = subprocess.run(["sh", str(LANE), "1", "sh", "-c", "echo main=${SP2_LANE_MAIN:-unset}"], env=env, cwd=tmp_path,
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and "main=unset" in r.stdout, (r.stdout, r.stderr)


def _big_assets(b):
    (b.repo / "web" / "assets").mkdir(parents=True)
    (b.repo / "web" / "assets" / "m.bin").write_bytes(os.urandom(2_000_000))  # more than the pipes hold


@pytest.mark.parametrize("zstd", ["1", "0"])  # zstd, and the gzip -1 fallback
def test_a_second_hash_differing_in_one_file_uploads_only_that_file(tmp_path, zstd):
    """The box keeps files by sha256: a worktree whose assets differ by one file sends one file, and the box
    still ends up with both complete sets."""
    b = Box(tmp_path)
    a = b.repo / "web" / "assets"
    a.mkdir(parents=True)
    (b.repo / "cad" / "out").mkdir(parents=True)
    for n in ("one", "two", "three"):
        (a / f"{n}.json").write_text(n * 500)
    (b.repo / "cad" / "out" / "plate.step").write_text("step" * 100)
    objects = b.fake / "boxhome" / "assets" / "objects"
    code, reason, err = b.run("echo", FAKE_ASSETS="1", SP2_SHIP_ZSTD=zstd, SP2_SHIP_LEGACY="1")
    assert reason == "", err
    assert code == 0 and b.count("upload") == 1 and len(list(objects.iterdir())) == 4, err
    (a / "two.json").write_text("changed" * 100)  # a new hash: the other three files are on the box already
    code, reason, err = b.run("echo", FAKE_ASSETS="1", SP2_SHIP_ZSTD=zstd, SP2_SHIP_LEGACY="1")
    assert reason == "", err
    assert code == 0 and b.count("upload") == 2 and len(list(objects.iterdir())) == 5, err
    sets = [p for p in (b.fake / "boxhome" / "assets").iterdir() if len(p.name) == 16]
    assert len(sets) == 2
    for s in sets:
        assert sorted(str(p.relative_to(s)) for p in s.rglob("*") if p.is_file()) == [
            "cad/out/plate.step", "web/assets/one.json", "web/assets/three.json", "web/assets/two.json"]
    code, reason, err = b.run("echo", FAKE_ASSETS="1", SP2_SHIP_ZSTD=zstd, SP2_SHIP_LEGACY="1")  # unchanged: nothing goes up
    assert (code, reason) == (0, "") and b.count("upload") == 2, err


def test_an_upload_that_makes_no_progress_is_killed_and_the_forward_exits_69(tmp_path):
    """The box takes no bytes (a saturated uplink): after the stall threshold the upload is killed, the ship
    fails with the reason, and lane.sh turns that into 69 rather than running the job on oscar."""
    b = Box(tmp_path)
    _big_assets(b)
    env = {"FAKE_ASSETS": "1", "FAKE_UPLOAD_SECS": "120", "SP2_SHIP_STALL_SECS": "3", "SP2_SHIP_LEGACY": "1"}
    t0 = time.monotonic()
    code, reason, err = b.run("echo", **env)
    assert time.monotonic() - t0 < 40, err
    assert "shipping to the box failed" in reason and b.count("run") == 0, (code, reason, err)
    assert "cloud-ship: upload of assets" in err and "stalled" in err and "uplink is saturated" in err, err
    assert not (b.fake / "assets-there").exists()
    lane = subprocess.run(["sh", str(LANE), "1", "echo", "hi"], env=b.env | env | {"SP2_LANE_MAIN": "1"}, cwd=b.repo,
                          capture_output=True, text=True, timeout=60)
    assert lane.returncode == 69 and "stalled" in lane.stderr, lane.stderr


def test_a_slow_upload_is_killed_after_the_slow_window(tmp_path):
    b = Box(tmp_path)
    _big_assets(b)
    code, reason, err = b.run("echo", FAKE_ASSETS="1", FAKE_UPLOAD_SECS="120", SP2_SHIP_STALL_SECS="1000", SP2_SHIP_LEGACY="1",
                              SP2_SHIP_SLOW_SECS="4", SP2_SHIP_MIN_BPS="10000000")
    assert "stalled (under 10.0 MB/s" in err and "shipping to the box failed" in reason, (code, reason, err)
