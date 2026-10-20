"""A ship that fails is tried again (tools/cloud-ship.sh cloud_ship_retry: SP2_SHIP_RETRIES = 2 more tries, SP2_SHIP_BACKOFF_S = 5 s then x3, 0 here),
and when every try fails the failure line carries cloud-ship's own last stderr line. tools/lane-remote.sh --available says why there is no cloud
(2: no key, 3: the day's budget is spent). Against the fake box of lane_remote_box.py; no AWS call is made."""

import os
import subprocess
import time
from pathlib import Path

from lane_remote_box import ROOT, Box

CAUSE = "Operation timed out"


def test_a_ship_that_fails_twice_is_retried_and_the_job_goes_to_the_box(tmp_path):
    b = Box(tmp_path)
    code, reason, err = b.run("echo", FAKE_SHIP_FAIL_N="2")
    assert (code, reason) == (0, ""), err
    assert b.count("shipfail") == 3 and b.count("run") == 1, err
    assert "try 2 of 3" in err and "try 3 of 3" in err and CAUSE in err


def test_when_every_try_fails_the_cause_is_in_the_message_not_only_in_a_log(tmp_path):
    b = Box(tmp_path)
    code, reason, err = b.run("echo", FAKE_SHIP_FAIL_N="99")
    assert code == 0 and "shipping to the box failed" in reason, (code, reason, err)  # (lane.sh runs the job here: a lane forward is the caller's own command)
    assert b.count("shipfail") == 3 and b.count("run") == 0
    assert CAUSE in err


def test_the_number_of_retries_is_adjustable(tmp_path):
    b = Box(tmp_path)
    b.run("echo", FAKE_SHIP_FAIL_N="99", SP2_SHIP_RETRIES="0")
    assert b.count("shipfail") == 1
    (tmp_path / "more").mkdir()
    b2 = Box(tmp_path / "more")
    b2.run("echo", FAKE_SHIP_FAIL_N="99", SP2_SHIP_RETRIES="4")
    assert b2.count("shipfail") == 5


def test_cloud_run_reports_a_failed_ship_with_its_cause_and_the_ship_tag(tmp_path):
    b = Box(tmp_path)
    r = subprocess.run(["bash", str(ROOT / "tools" / "cloud-run.sh"), "--up", "--allow-tests", "-w", "1", "@work", "echo hi"],
                       env=b.env | {"FAKE_SHIP_FAIL_N": "99"}, cwd=b.repo, capture_output=True, text=True, timeout=90)
    assert r.returncode == 69, (r.stdout, r.stderr)
    assert "@@SP2 unavailable=ship" in r.stderr
    assert "shipping to the box failed: " in r.stderr and CAUSE in r.stderr.split("shipping to the box failed:")[-1]
    assert b.count("shipfail") == 3


def _available(tmp: Path, *, key: bool, spent: bool) -> int:
    home = tmp / "home"
    (home / ".secrets").mkdir(parents=True)
    if key:
        (home / ".secrets" / "sp2-cloud.pem").write_text("k")
    state = tmp / "state"
    state.mkdir()
    now = int(time.time())
    if spent:
        (state / "ledger").write_text(f"i-old {now - 300} 0 {now}\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")} | {
        "HOME": str(home), "SP2_CLOUD_STATE": str(state), "CLOUD_RATE": "1000"}
    return subprocess.run(["bash", str(ROOT / "tools" / "lane-remote.sh"), "--available"], env=env, cwd=ROOT, capture_output=True, timeout=60).returncode


def test_available_says_why_there_is_no_cloud(tmp_path):
    assert _available(tmp_path / "ok", key=True, spent=False) == 0
    assert _available(tmp_path / "nokey", key=False, spent=False) == 2
    assert _available(tmp_path / "spent", key=True, spent=True) == 3
