"""tools/lane.sh: a job takes ⌈2·n·GB⌉ half-GB slots; a narrow one starts beside a
wide one, a job that does not fit waits for its slots, the old lanes count while
held, GB per process defaults by the caller's checkout, and the job's exit status
comes back. Local by default (the cloud only with SP2_CLOUD=1); the slots are the RAM less the reserve; a
job waits while the available memory would fall under the floor."""

import os
import subprocess
import time
from pathlib import Path

import pytest

from tests.lane_harness import stderr, until
from tests.lane_harness import reaped  # noqa: F401 — autouse: the test's lanes are torn down at its end

ROOT = Path(__file__).resolve().parent.parent
LANE = ROOT / "tools" / "lane.sh"


def env(tmp: Path, slots: int, gb: str | None = "0.5") -> dict:
    e = {k: v for k, v in os.environ.items() if not k.startswith(("SP2_LANE", "SP2_CLOUD", "SP2_PLAT", "SP2_LOCAL"))}
    e["SP2_LANE_MAIN"] = "1"  # run THIS lane.sh, not the main checkout's copy it would hand over to
    e |= {"SP2_LANE_DIR": str(tmp / "lane"), "SP2_LANE_OLD": str(tmp / "old"),
          "SP2_LANE_LEGACY": str(tmp / "heavy.lock"), "SP2_LANE_SLOTS": str(slots),
          "SP2_PLAT_AVAIL_GB": "1000", "SP2_PLAT_SWAPPING": "0",  # the real memory gate has its own tests: here the machine's memory is not the question
          "SP2_LANE_GUARD_TICK": "0.1", "SP2_LANE_RAMP_S": "0"}  # the guard's look every 0.1 s (1 s): tests count its passes
    return e | ({"SP2_LANE_GB": gb} if gb else {})


def lane(tmp: Path, slots: int, n: int, cmd: str, **kw) -> subprocess.Popen[str]:
    """n processes of half a GB: n slots."""
    return subprocess.Popen(["sh", str(LANE), str(n), "sh", "-c", cmd], env=env(tmp, slots),
                            stderr=subprocess.PIPE, text=True, **kw)


def test_a_narrow_job_runs_beside_a_wide_one_and_a_wide_one_waits(tmp_path):
    go = tmp_path / "go"
    wide = lane(tmp_path, 3, 2, f'echo $SP2_WORKERS > {tmp_path}/w1; while [ ! -e {go} ]; do sleep 0.05; done')
    until(tmp_path / "w1", 10)
    narrow = lane(tmp_path, 3, 1, f"echo $SP2_WORKERS > {tmp_path}/n1")
    assert narrow.wait(10) == 0, stderr(narrow)  # the third slot: no wait behind the wide job
    other = lane(tmp_path, 3, 2, f"touch {tmp_path}/w2")
    time.sleep(3)  # a scan and a retry
    assert not (tmp_path / "w2").exists(), "two 2-slot jobs ran in a 3-slot lane"
    go.touch()
    assert wide.wait(10) == 0 and other.wait(10) == 0
    assert (tmp_path / "w1").read_text().strip() == "2" and (tmp_path / "n1").read_text().strip() == "1"
    assert "waiting for 2 of 3 slots" in stderr(other)


def test_a_wide_waiter_is_not_starved_by_narrow_ones(tmp_path):
    """Queued first, a 2-slot job gets the slots as they free; a 1-slot job queued later does not
    take the one slot that frees first."""
    go1, go2 = tmp_path / "go1", tmp_path / "go2"
    held = [lane(tmp_path, 3, 2, f"touch {tmp_path}/a; while [ ! -e {go1} ]; do sleep 0.05; done"),
            lane(tmp_path, 3, 1, f"touch {tmp_path}/b; while [ ! -e {go2} ]; do sleep 0.05; done")]
    until(tmp_path / "a", 10)
    until(tmp_path / "b", 10)
    wide = lane(tmp_path, 3, 2, f"date +%s.%N > {tmp_path}/w; sleep 1")
    time.sleep(1.5)  # queued first
    narrow = lane(tmp_path, 3, 1, f"touch {tmp_path}/x")
    time.sleep(1)
    go2.touch()  # one slot free: the wide job's, not yet enough for it
    time.sleep(3)
    assert not (tmp_path / "x").exists(), "the narrow job took the slot the older wide job waits for"
    go1.touch()
    assert all(p.wait(15) == 0 for p in [*held, wide, narrow])
    assert (tmp_path / "x").exists() and not list((tmp_path / "lane" / "queue").iterdir())


@pytest.mark.parametrize(("lock", "weight"), [("heavy.lock", 24), ("old/1.lock", 6)])
def test_the_old_lanes_count_while_held(tmp_path, lock, weight):
    """The single lock is 12 GB, a slot of the 3-GB lane 3 GB: 24 and 6 half-GB slots."""
    go, path = tmp_path / "go", tmp_path / lock
    path.parent.mkdir(exist_ok=True)
    old = subprocess.Popen(["lockf", "-k", str(path), "sh", "-c",
                            f"touch {tmp_path}/held; while [ ! -e {go} ]; do sleep 0.05; done"])
    until(tmp_path / "held", 10)
    assert lane(tmp_path, weight + 1, 1, "true").wait(10) == 0  # one spare
    two = lane(tmp_path, weight + 1, 2, f"touch {tmp_path}/two")
    time.sleep(3)
    assert not (tmp_path / "two").exists()
    go.touch()
    assert old.wait(10) == 0 and two.wait(10) == 0


def free(lock: Path) -> bool:
    """Not held: free on one of two probes 0.2 s apart (the guard's own probe holds it for a few ms)."""
    probe = lambda: subprocess.run(["lockf", "-k", "-s", "-t", "0", str(lock), "true"]).returncode == 0
    return probe() or (time.sleep(0.2) or probe())


def wait_for(cond, timeout: float, what: str) -> None:
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, what
        time.sleep(0.2)


def test_the_guard_fills_the_old_lane_while_this_one_has_no_room(tmp_path):
    """8 slots, a 4-slot job: no room for an old job (6), so the guard holds the old lane's slot files (the
    old copies find their lane full); a 2-slot job still starts (the guard's holds do not count); the lane
    empty, the guard lets go and leaves."""
    go, old = tmp_path / "go", tmp_path / "old"
    old.mkdir()
    job = lane(tmp_path, 8, 4, f"touch {tmp_path}/a; while [ ! -e {go} ]; do sleep 0.05; done")
    until(tmp_path / "a", 60)
    marks = tmp_path / "lane" / "guard"
    wait_for(lambda: all((marks / str(o)).exists() for o in range(10)), 60, "the guard left an old slot free")
    assert not any(free(old / f"{o}.lock") for o in range(10))
    assert lane(tmp_path, 8, 2, "true").wait(10) == 0
    go.touch()
    assert job.wait(10) == 0
    wait_for(lambda: free(old / "0.lock") and free(tmp_path / "lane" / "guard.lock"), 15, "the guard stayed")


def guard_passes(tmp: Path) -> int:
    """The looks the guard has had so far (tools/lane.sh guard: one a pass over the lanes)."""
    try:
        return int((tmp / "lane" / "guard.pass").read_text() or 0)
    except (FileNotFoundError, ValueError):
        return 0


def test_the_guard_leaves_the_old_lane_room_this_one_has(tmp_path):
    """Counted in the guard's passes, not seconds: a loaded box delays them, not the verdict."""
    go, old = tmp_path / "go", tmp_path / "old"
    old.mkdir()
    job = lane(tmp_path, 20, 4, f"touch {tmp_path}/a; while [ ! -e {go} ]; do sleep 0.05; done")
    until(tmp_path / "a", 60)
    wait_for(lambda: not free(tmp_path / "lane" / "guard.lock"), 60, "no guard")
    seen = guard_passes(tmp_path)
    while guard_passes(tmp_path) < seen + 10:  # 16 spare: room for an old job beside it, ten looks later still
        assert free(old / "0.lock") and not list((tmp_path / "lane" / "guard").iterdir())
        time.sleep(0.05)
    go.touch()
    assert job.wait(60) == 0


@pytest.mark.parametrize(("args", "slots", "label"), [
    (["-m", "1.5", "1"], 3, "1 × 1.5 GB"), (["-m", "0.75", "1"], 2, "1 × 0.75 GB"),  # rounded up
    (["-m", "2", "3"], 12, "3 × 2 GB")])
def test_gb_per_process_sets_the_slots(tmp_path, args, slots, label):
    r = subprocess.run(["sh", str(LANE), *args, "sh", "-c", "echo $SP2_WORKERS"], env=env(tmp_path, 20, None),
                       capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == args[2], r.stderr
    assert f"lane: {slots} of 20 slots ({label})" in r.stderr


def test_the_callers_checkout_sets_the_default(tmp_path):
    """1 GB a process where HEAD has balance/visual.py (the plant without the visual meshes), else 3:
    an older branch, or not a checkout at all."""
    old = tmp_path / "old"
    old.mkdir()
    git = ["git", "-C", str(old), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    (old / "a").write_text("a")
    subprocess.run([*git, "add", "a"], check=True)
    subprocess.run([*git, "commit", "-qm", "a"], check=True)
    bare = tmp_path / "bare"
    bare.mkdir()
    has = subprocess.run(["git", "cat-file", "-e", "HEAD:balance/visual.py"], cwd=ROOT).returncode == 0
    for cwd, gb in ((ROOT, 1 if has else 3), (old, 3), (bare, 3)):
        r = subprocess.run(["sh", str(LANE), "2", "true"], env=env(tmp_path, 20, None), cwd=cwd,
                           capture_output=True, text=True)
        assert r.returncode == 0 and f"lane: {4 * gb} of 20 slots (2 × {gb} GB)" in r.stderr, (cwd, r.stderr)


@pytest.mark.parametrize(("code", "want"), [(0, 0), (3, 3), (75, 1)])  # 75 is lockf's "held": the job's own is 1
def test_the_jobs_exit_status(tmp_path, code, want):
    assert lane(tmp_path, 2, 1, f"exit {code}").wait(10) == want


@pytest.mark.parametrize("reserve", [None, "6", "10"])
def test_memory_less_the_reserve_sets_the_slots(tmp_path, reserve):
    """2·(RAM − SP2_LANE_RESERVE GB) half-GB slots (reserve 4 unless set), at least 2, no cap (oscar's own cap, SP2_OSCAR_SLOTS, is lifted)."""
    ram = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout) // 2**30
    want = max(2 * (ram - int(reserve or 4)), 2)
    e = {k: v for k, v in env(tmp_path, 0).items() if k != "SP2_LANE_SLOTS"} | {"SP2_OSCAR_UNCAPPED": "1"} | ({"SP2_LANE_RESERVE": reserve} if reserve else {})
    r = subprocess.run(["sh", str(LANE), "99", "sh", "-c", "echo $SP2_WORKERS"], env=e, capture_output=True, text=True)
    assert r.returncode == 0 and f"lane: {want} of {want} slots" in r.stderr and r.stdout.strip() == str(want), r.stderr


def test_a_job_wider_than_the_lane_runs_with_the_processes_that_fit(tmp_path):
    """Not an exit 2: p is clamped (SP2_WORKERS follows it), at least 1 and never more slots than the lane."""
    for args, slots, workers, taken in ((["3"], 4, 2, 4), (["-m", "1", "9"], 8, 4, 8), (["-m", "5", "1"], 8, 1, 8)):
        e = env(tmp_path, slots, "1" if args[0] == "3" else None)
        r = subprocess.run(["sh", str(LANE), *args, "sh", "-c", "echo $SP2_WORKERS"], env=e, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip() == str(workers), (args, r.stderr)
        assert f"lane: {taken} of {slots} slots" in r.stderr and "do not fit the lane" in r.stderr


@pytest.mark.parametrize(("cap", "want"), [(None, "40"), ("6", "6")])
def test_the_slot_cap_applies_only_when_set(tmp_path, cap, want):
    """No 8-slot cap any more: SP2_LANE_SLOTS=40 stays 40; SP2_LANE_CAP, when set, holds it."""
    e = env(tmp_path, 40, "0.5") | ({"SP2_LANE_CAP": cap} if cap else {})
    r = subprocess.run(["sh", str(LANE), "40", "sh", "-c", "echo $SP2_WORKERS"], env=e, capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == want and f"lane: {want} of {want} slots" in r.stderr, r.stderr


def fake_tools(tmp: Path) -> Path:
    """A copy of lane.sh, lane-mem.sh and plat.sh beside a lane-remote.sh that only leaves a mark (the forward was attempted)."""
    d = tmp / "tools"
    d.mkdir()
    for f in ("lane.sh", "lane-mem.sh", "plat.sh"):
        (d / f).write_text((ROOT / "tools" / f).read_text())
    (d / "lane-remote.sh").write_text(f'touch "{tmp}/forwarded"\nexit 0\n')
    return d / "lane.sh"


def test_the_lane_is_local_unless_the_cloud_is_asked_for(tmp_path):
    """Without SP2_CLOUD the job runs here and lane-remote.sh is never called; SP2_CLOUD=1 forwards (the
    fake forwarder took the job: it did not run here); SP2_LOCAL=1 beats SP2_CLOUD=1."""
    lane_sh = fake_tools(tmp_path)
    e = env(tmp_path, 4, "0.5")
    ran = lambda extra: subprocess.run(["sh", str(lane_sh), "1", "echo", "ran-here"], env=e | extra, cwd=tmp_path,
                                       capture_output=True, text=True, timeout=30)
    r = ran({})
    assert r.returncode == 0 and "ran-here" in r.stdout and not (tmp_path / "forwarded").exists(), r.stderr
    r = ran({"SP2_CLOUD": "1", "SP2_LOCAL": "1"})
    assert "ran-here" in r.stdout and not (tmp_path / "forwarded").exists(), r.stderr
    r = ran({"SP2_CLOUD": "1"})
    assert r.returncode == 0 and "ran-here" not in r.stdout and (tmp_path / "forwarded").exists(), r.stderr


def test_a_job_waits_while_the_available_memory_would_fall_under_the_floor(tmp_path):
    """2 slots = 1 GB with the floor at 2 GB needs 3 GB available. With 2.5 it waits (and says why once);
    the available memory rises (a training run ended) and it runs. A job that fits runs at once."""
    avail = tmp_path / "avail"
    avail.write_text("2.5\n")
    e = env(tmp_path, 8, "0.5") | {"SP2_LANE_FLOOR_GB": "2", "SP2_PLAT_AVAIL_GB": "", "SP2_PLAT_AVAIL_FILE": str(avail),
                                   "SP2_LANE_MEMHINT_S": "1"}  # the long-wait hint after 1 s (300)
    job = lambda n: subprocess.Popen(["sh", str(LANE), str(n), "sh", "-c", f"touch {tmp_path}/ran{n}"], env=e,
                                     stderr=subprocess.PIPE, text=True)
    one = job(1)  # 0.5 GB: 2.5 − 0.5 = 2.0, at the floor
    assert one.wait(10) == 0 and (tmp_path / "ran1").exists(), stderr(one)
    two = job(2)
    time.sleep(3)  # a few looks
    assert two.poll() is None and not (tmp_path / "ran2").exists(), "admitted with 2.5 GB available and a 2 GB floor"
    avail.write_text("3.0\n")
    assert two.wait(10) == 0 and (tmp_path / "ran2").exists()
    err = stderr(two)
    assert err.count("lane: waiting for memory") == 1 and "2.5 GB available" in err, err
    assert err.count("still waiting for memory after") == 1 and "/usr/bin/time -l" in err, err  # once, with how to measure -m
    assert not list((tmp_path / "lane" / "queue").iterdir())


def test_a_job_waits_while_the_machine_pages_whatever_is_available(tmp_path):
    """2026-10-23: oscar showed 3 GB "available" (free + inactive) while it thrashed (3.9 GB swap, load 90, CPU 38 % idle).
    Paging (plat_swapping) holds a job however much is available, says why once, and the job runs when it stops."""
    swapping = tmp_path / "swapping"
    swapping.write_text("1\n")
    e = env(tmp_path, 8, "0.5") | {"SP2_PLAT_SWAPPING": "", "SP2_PLAT_SWAPPING_FILE": str(swapping)}
    job = subprocess.Popen(["sh", str(LANE), "1", "sh", "-c", f"touch {tmp_path}/ran"], env=e, stderr=subprocess.PIPE, text=True)
    time.sleep(3)
    assert job.poll() is None and not (tmp_path / "ran").exists(), "admitted while the machine pages"
    swapping.write_text("0\n")
    assert job.wait(10) == 0 and (tmp_path / "ran").exists()
    err = stderr(job)
    assert err.count("the machine is paging") == 1, err


@pytest.mark.parametrize("args", [[], ["0", "true"], ["x", "true"], ["2"], ["-m"],
                                  ["-m", "1"], ["-m", "x", "1", "true"], ["-m", "0", "1", "true"]])
def test_usage(tmp_path, args):
    """Bad arguments."""
    r = subprocess.run(["sh", str(LANE), *args], env=env(tmp_path, 2, "1"), capture_output=True)
    assert r.returncode == 2, r.stderr


def test_oscar_the_laptop_in_use_has_a_small_lane(tmp_path):
    """Heavy work lives on felix (tools/run.sh): on oscar the lane is SP2_OSCAR_SLOTS (4) at most; felix keeps all of its slots."""
    e = {k: v for k, v in env(tmp_path, 0).items() if k != "SP2_LANE_SLOTS"}
    for machine, want in (("oscar", 4), ("felix", None)):
        r = subprocess.run(["sh", str(LANE), "1", "sh", "-c", "echo $SP2_WORKERS"], env=e | {"SP2_PLAT_MACHINE": machine}, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        slots = int(r.stderr.split("lane: ")[1].split(" of ")[1].split(" slots")[0])
        assert (slots == want) if want else (slots > 4), (machine, r.stderr)
