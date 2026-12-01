"""A lane job that could never be admitted does not wait for ever. 2026-10-25, felix idle (24/24 slots free, 11.5 GB available): `-m 1.2 8 …` =
9.6 GB = 20 slots, + the 2 GB floor = 11.6 > 11.5; it waited 26+ min, two of them at the head of the queue. Now: not admitted even with every lane
job ended (available + what the running jobs are charged < n/2 + floor) for SP2_LANE_NEVER_S s running -> exit 76 with the numbers and the largest
request that fits; a shortfall that clears meanwhile (memory outside the lane) is just a wait. tools/run.sh sends "never here" to the other Mac."""

import os
import subprocess
import time
from pathlib import Path

from tests.lane_harness import stderr
from tests.waiting import path_appears
from tests.lane_harness import reaped  # noqa: F401 — autouse: the test's lanes are torn down at its end
from tests.test_lane_place import FITS, Box, place

ROOT = Path(__file__).resolve().parent.parent
LANE = ROOT / "tools" / "lane.sh"


def env(tmp: Path, slots: str = "8", **extra: str) -> dict:
    e = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")}
    return e | {"SP2_LANE_MAIN": "1", "SP2_LANE_DIR": str(tmp / "lane"), "SP2_LANE_OLD": str(tmp / "old"), "SP2_LANE_LEGACY": str(tmp / "heavy.lock"),
                "SP2_LANE_SLOTS": slots, "SP2_LANE_RAMP_S": "0", "SP2_LANE_GUARD_TICK": "0.1", "SP2_PLAT_AVAIL_FILE": str(tmp / "avail"),
                "SP2_PLAT_SWAPPING": "0", "SP2_PLAT_SWAPUSED_MB": "0", "SP2_LANE_WATCH_IDLE_S": "2", "SP2_LANE_NEVER_S": "0"} | extra


def avail(tmp: Path, gb: str) -> None:
    (tmp / "avail").write_text(gb + "\n")


def lane(tmp: Path, e: dict, gb: str, n: int, *cmd: str) -> subprocess.Popen[str]:
    return subprocess.Popen(["sh", str(LANE), "-m", gb, str(n), *(cmd or ("true",))], env=e, stderr=subprocess.PIPE, text=True)


def test_the_felix_incident_is_refused_with_the_numbers_and_the_largest_that_fits(tmp_path):
    avail(tmp_path, "11.5")
    e = env(tmp_path, "24")
    p = lane(tmp_path, e, "1.2", 8, "touch", str(tmp_path / "ran"))
    assert p.wait(30) == 76
    err = stderr(p)
    assert not (tmp_path / "ran").exists()
    assert "lane: refused (exit 76)" in err and "11.5 GB available + 0.0 GB the running lane jobs hold" in err and "20 slots" in err, err
    assert "7 processes at -m 1.2" in err and "8 processes at -m 1.1" in err, err
    assert list((tmp_path / "lane" / "queue").iterdir()) == []  # no ticket left at the head of the queue
    for gb, n in (("1.2", 7), ("1.1", 8)):  # what it names fits
        assert lane(tmp_path, e, gb, n).wait(30) == 0


def test_with_less_than_the_floor_nothing_fits(tmp_path):
    avail(tmp_path, "1.5")
    p = lane(tmp_path, env(tmp_path), "0.5", 1)
    assert p.wait(30) == 76 and "nothing fits on this machine now" in stderr(p)


def test_a_request_that_fits_once_a_running_job_ends_waits_as_before(tmp_path):
    """2 GB asked, 2.5 GB available, a job charged 2 GB: 2.5 + 2 = 4.5 >= the floor 2 + 2, so not never; it waits for memory, it is not refused.
    (2.5 is over the floor: the watchdog stops no one.)"""
    avail(tmp_path, "100")
    e = env(tmp_path)
    go = tmp_path / "go"
    held = lane(tmp_path, e, "0.5", 4, "sh", "-c", f"touch {tmp_path}/up; while [ ! -e {go} ]; do sleep 0.05; done")
    path_appears(tmp_path / "up", 20)
    avail(tmp_path, "2.5")
    waiter = lane(tmp_path, e, "0.5", 4, "touch", str(tmp_path / "ran"))
    time.sleep(4)
    assert waiter.poll() is None and not (tmp_path / "ran").exists()  # waiting (SP2_LANE_NEVER_S=0 would have refused a never at once)
    avail(tmp_path, "100")  # the memory outside the lane is back
    assert waiter.wait(30) == 0 and (tmp_path / "ran").exists()
    go.touch()
    assert held.wait(20) == 0
    err = stderr(waiter)
    assert "waiting for memory" in err and "lane: refused" not in err and "WARNING" not in err, err


def test_a_shortfall_that_clears_within_the_bound_is_a_wait_said_once(tmp_path):
    avail(tmp_path, "1.0")
    p = lane(tmp_path, env(tmp_path, SP2_LANE_NEVER_S="60"), "0.5", 2, "touch", str(tmp_path / "ran"))
    time.sleep(5)  # (several rounds)
    assert p.poll() is None
    avail(tmp_path, "100")
    assert p.wait(30) == 0 and (tmp_path / "ran").exists()
    err = stderr(p)
    assert err.count("WARNING") == 1 and "lane: refused" not in err and "in 60 s" in err, err


def test_a_shortfall_that_holds_gives_up_after_the_bound_not_before(tmp_path):
    avail(tmp_path, "1.0")
    t0 = time.monotonic()
    p = lane(tmp_path, env(tmp_path, SP2_LANE_NEVER_S="4"), "0.5", 2, "touch", str(tmp_path / "ran"))
    time.sleep(2)
    assert p.poll() is None  # inside the bound
    assert p.wait(30) == 76 and time.monotonic() - t0 >= 4
    err = stderr(p)
    assert err.count("WARNING") == 1 and "lane: refused (exit 76)" in err and not (tmp_path / "ran").exists()


def remote(b: Box, fit: int, score: float) -> None:
    (b.t / "remote-room").write_text(f"room {fit} {score} 2 0.5 2 8 0 0 0.00 1.0 0\n")


def test_run_sh_sends_never_here_to_the_other_mac_even_when_it_is_full_too(tmp_path):
    b = Box(tmp_path)
    b.set_avail("1.0")  # nothing running here: 3 GB asked with the floor, 1 available -> never (fit 2)
    dry = ("--dry", "-m", "0.5", "2", "true")
    remote(b, 1, 0)
    r = b.run(*dry)
    assert place(r) == "felix" and "can never run here, 2.0 GB short even with the lane empty" in r.stdout, r.stdout
    remote(b, 0, 9.0)  # full there, a long way: queued there all the same (here, waiting cannot help)
    r = b.run(*dry)
    assert place(r) == "felix" and "queued there" in r.stdout, r.stdout


def test_run_sh_does_not_queue_a_job_on_a_mac_where_it_never_fits(tmp_path):
    b = Box(tmp_path)
    b.full("0")  # here: full (a job holds 3 GB), short, not never
    remote(b, 2, 0.5)  # the other Mac could never run it: not there, though its score is the smaller one
    assert place(b.run("--dry", "-m", "0.5", "2", "true")) == "here"


def test_never_on_both_macs_is_the_lanes_refusal(tmp_path):
    b = Box(tmp_path)
    b.set_avail("1.0")
    remote(b, 2, 0.5)
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert place(r) == "here" and "refused by the lane" in r.stdout, r.stdout
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo ran > ../ran", SP2_LANE_NEVER_S="0")  # the lane here refuses it, with the numbers
    assert r.returncode == 76 and not (tmp_path / "ran").exists() and "lane: refused (exit 76)" in r.stderr, r.stderr
    assert b.ssh_calls() and b.stub_args() == []


def test_never_here_and_the_other_mac_not_answering_is_the_lanes_refusal(tmp_path):
    b = Box(tmp_path)
    b.set_avail("1.0")
    (tmp_path / "ssh-down").touch()
    r = b.run("-m", "0.5", "2", "true", SP2_LANE_NEVER_S="0")
    assert r.returncode == 76 and "did not answer" in r.stderr, r.stderr
    b.set_avail(FITS)
    assert b.run("-m", "0.5", "2", "true").returncode == 0
