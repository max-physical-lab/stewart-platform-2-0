"""tools/lane.sh: a job takes ⌈2·n·GB⌉ half-GB slots; a narrow one starts beside a
wide one, a job that does not fit waits for its slots, GB per process defaults
by the caller's checkout, and the job's exit status
comes back. The slots are the RAM less the reserve; a
job waits while the available memory would fall under the floor."""

import subprocess
import sys
from functools import partial
from pathlib import Path

import pytest

from tests.helpers import stderr
from tests.lane_harness import env as lane_env, ram_gb

_lane_env = partial(lane_env, SP2_PLAT_AVAIL_GB="1000")  # the machine has 1000 GB free: memory is not the question here


def env(tmp: Path, slots: int | str | None = None, **extra: str) -> dict:
    """The lane tests' environment: their stage jobs go under tmp (never the checkout's design/out: #320)."""
    return _lane_env(tmp, slots, **({"SP2_STAGES_DIR": str(tmp / "stages")} | extra))


from tests.waiting import path_appears, wait_until
from tests.lane_harness import queued, reaped, rounds  # noqa: F401 — reaped: autouse, the test's lanes are torn down at its end

ROOT = Path(__file__).resolve().parent.parent
LANE = ROOT / "tools" / "lane.sh"


def lane(tmp: Path, slots: int, n: int, cmd: str, **kw) -> subprocess.Popen[str]:
    """n processes of half a GB: n slots."""
    return subprocess.Popen(["sh", str(LANE), str(n), "sh", "-c", cmd], env=env(tmp, slots, SP2_LANE_GB="0.5"), stderr=subprocess.PIPE, text=True, **kw)


def test_a_narrow_job_runs_beside_a_wide_one_and_a_wide_one_waits(tmp_path):
    go = tmp_path / "go"
    wide = lane(tmp_path, 3, 2, f"echo $SP2_WORKERS > {tmp_path}/w1; while [ ! -e {go} ]; do sleep 0.05; done")
    path_appears(tmp_path / "w1", 10)
    narrow = lane(tmp_path, 3, 1, f"echo $SP2_WORKERS > {tmp_path}/n1")
    assert narrow.wait(10) == 0, stderr(narrow)  # the third slot: no wait behind the wide job
    other = lane(tmp_path, 3, 2, f"touch {tmp_path}/w2")
    rounds(queued(tmp_path, other, 2))  # queued, and looked at twice: the lane has no room for it
    assert not (tmp_path / "w2").exists(), "two 2-slot jobs ran in a 3-slot lane"
    go.touch()
    assert wide.wait(10) == 0 and other.wait(10) == 0
    assert (tmp_path / "w1").read_text().strip() == "2" and (tmp_path / "n1").read_text().strip() == "1"
    assert "waiting for 2 of 3 slots" in stderr(other)


def test_a_wide_waiter_is_not_starved_by_narrow_ones(tmp_path):
    """Queued first, a 2-slot job gets the slots as they free; a 1-slot job queued later does not
    take the one slot that frees first."""
    go1, go2 = tmp_path / "go1", tmp_path / "go2"
    held = [
        lane(tmp_path, 3, 2, f"touch {tmp_path}/a; while [ ! -e {go1} ]; do sleep 0.05; done"),
        lane(tmp_path, 3, 1, f"touch {tmp_path}/b; while [ ! -e {go2} ]; do sleep 0.05; done"),
    ]
    path_appears(tmp_path / "a", 10)
    path_appears(tmp_path / "b", 10)
    wide = lane(tmp_path, 3, 2, f"date +%s.%N > {tmp_path}/w; sleep 1")
    queued(tmp_path, wide, 2)  # queued first
    narrow = lane(tmp_path, 3, 1, f"touch {tmp_path}/x")
    narrow_ticket = queued(tmp_path, narrow, 1)
    go2.touch()  # one slot free: the wide job's, not yet enough for it
    rounds(narrow_ticket)
    assert not (tmp_path / "x").exists(), "the narrow job took the slot the older wide job waits for"
    go1.touch()
    assert all(p.wait(15) == 0 for p in [*held, wide, narrow])
    assert (tmp_path / "x").exists() and not list((tmp_path / "lane" / "queue").iterdir())


@pytest.mark.parametrize(
    ("args", "slots", "label"),
    [
        (["-m", "1.5", "1"], 3, "1 × 1.5 GB"),
        (["-m", "0.75", "1"], 2, "1 × 0.75 GB"),  # rounded up
        (["-m", "2", "3"], 12, "3 × 2 GB"),
    ],
)
def test_gb_per_process_sets_the_slots(tmp_path, args, slots, label):
    r = subprocess.run(["sh", str(LANE), *args, "sh", "-c", "echo $SP2_WORKERS"], env=env(tmp_path, 20), capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == args[2], r.stderr
    assert f"lane: {slots} of 20 slots ({label})" in r.stderr


def test_the_callers_checkout_sets_the_default(tmp_path):
    """1 GB a process where HEAD has plant/visual.py (the plant without the visual meshes), else 3:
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
    has = subprocess.run(["git", "cat-file", "-e", "HEAD:plant/visual.py"], cwd=ROOT).returncode == 0
    for cwd, gb in ((ROOT, 1 if has else 3), (old, 3), (bare, 3)):
        r = subprocess.run(["sh", str(LANE), "2", "true"], env=env(tmp_path, 20), cwd=cwd, capture_output=True, text=True)
        assert r.returncode == 0 and f"lane: {4 * gb} of 20 slots (2 × {gb} GB)" in r.stderr, (cwd, r.stderr)


@pytest.mark.parametrize(("code", "want"), [(0, 0), (3, 3), (75, 1)])  # 75 is lockf's "held": the job's own is 1
def test_the_jobs_exit_status(tmp_path, code, want):
    assert lane(tmp_path, 2, 1, f"exit {code}").wait(10) == want


@pytest.mark.parametrize("reserve", [None, "6", "10"])
def test_memory_less_the_reserve_sets_the_slots(tmp_path, reserve):
    """2·(RAM − SP2_LANE_RESERVE GB) half-GB slots (reserve 4 unless set), at least 2, no cap (oscar's own cap, SP2_OSCAR_SLOTS, is lifted)."""
    ram = ram_gb()
    want = max(2 * (ram - int(reserve or 4)), 2)
    e = (
        {k: v for k, v in env(tmp_path, 0, SP2_LANE_GB="0.5").items() if k != "SP2_LANE_SLOTS"}
        | {"SP2_OSCAR_UNCAPPED": "1"}
        | ({"SP2_LANE_RESERVE": reserve} if reserve else {})
    )
    r = subprocess.run(["sh", str(LANE), "99", "sh", "-c", "echo $SP2_WORKERS"], env=e, capture_output=True, text=True)
    assert r.returncode == 0 and f"lane: {want} of {want} slots" in r.stderr and r.stdout.strip() == str(want), r.stderr


def test_a_job_wider_than_the_lane_runs_with_the_processes_that_fit(tmp_path):
    """Not an exit 2: p is clamped (SP2_WORKERS follows it), at least 1 and never more slots than the lane."""
    for args, slots, workers, taken in ((["3"], 4, 2, 4), (["-m", "1", "9"], 8, 4, 8), (["-m", "5", "1"], 8, 1, 8)):
        e = env(tmp_path, slots, **({"SP2_LANE_GB": "1"} if args[0] == "3" else {}))
        r = subprocess.run(["sh", str(LANE), *args, "sh", "-c", "echo $SP2_WORKERS"], env=e, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip() == str(workers), (args, r.stderr)
        assert f"lane: {taken} of {slots} slots" in r.stderr and "do not fit the lane" in r.stderr


def test_a_lane_inside_a_lane_job_runs_in_its_grant_with_no_second_admission(tmp_path):
    """11-30: test:changed under a lane job asked the lane for 12 slots while its parent held 8 and waited for that parent for good. Inside
    a job (SP2_LANE_HELD) lane.sh runs at once, clamped to the parent's slots: here the lane is full (the parent holds all 4)."""
    inner = f"sh {LANE} -m 2.9 2 sh -c 'echo inner $SP2_WORKERS $SP2_LANE_HELD'"
    e = env(tmp_path, 4)
    r = subprocess.run(["sh", str(LANE), "-m", "1", "2", "sh", "-c", f"echo outer $SP2_LANE_HELD; {inner}"], env=e, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.split("\n")[:2] == ["outer 4", "inner 1 4"], (r.stdout, r.stderr)
    assert "inside a lane job's grant (4 slots)" in r.stderr and "waiting" not in r.stderr


@pytest.mark.parametrize(("cap", "want"), [(None, "40"), ("6", "6")])
def test_the_slot_cap_applies_only_when_set(tmp_path, cap, want):
    """No 8-slot cap any more: SP2_LANE_SLOTS=40 stays 40; SP2_LANE_CAP, when set, holds it."""
    e = env(tmp_path, 40, SP2_LANE_GB="0.5") | ({"SP2_LANE_CAP": cap} if cap else {})
    r = subprocess.run(["sh", str(LANE), "40", "sh", "-c", "echo $SP2_WORKERS"], env=e, capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == want and f"lane: {want} of {want} slots" in r.stderr, r.stderr


def test_a_job_waits_while_the_available_memory_would_fall_under_the_floor(tmp_path):
    """2 slots = 1 GB with the floor at 2 GB needs 3 GB available. With 2.5 it waits (and says why once);
    the available memory rises (a training run ended) and it runs. A job that fits runs at once."""
    avail = tmp_path / "avail"
    avail.write_text("2.5\n")
    e = env(tmp_path, 8, SP2_LANE_GB="0.5") | {
        "SP2_LANE_FLOOR_GB": "2",
        "SP2_PLAT_AVAIL_GB": "",
        "SP2_PLAT_AVAIL_FILE": str(avail),
        "SP2_LANE_MEMHINT_S": "1",
    }  # the long-wait hint after 1 s (300)
    job = lambda n: subprocess.Popen(["sh", str(LANE), str(n), "sh", "-c", f"touch {tmp_path}/ran{n}"], env=e, stderr=subprocess.PIPE, text=True)
    one = job(1)  # 0.5 GB: 2.5 − 0.5 = 2.0, at the floor
    assert one.wait(10) == 0 and (tmp_path / "ran1").exists(), stderr(one)
    # stderr to a file: the hint is waited for, not counted in rounds (a round that admits the job would race the hint's own round)
    err_file = tmp_path / "err2"
    two = subprocess.Popen(["sh", str(LANE), "2", "sh", "-c", f"touch {tmp_path}/ran2"], env=e, stderr=err_file.open("w"), text=True)
    queued(tmp_path, two, 2)
    wait_until(lambda: "still waiting for memory after" in err_file.read_text(), 30, "the memory hint, one round past the 1 s hint interval")
    assert two.poll() is None and not (tmp_path / "ran2").exists(), "admitted with 2.5 GB available and a 2 GB floor"
    avail.write_text("3.0\n")
    assert two.wait(10) == 0 and (tmp_path / "ran2").exists()
    err = err_file.read_text()
    assert err.count("lane: waiting for memory") == 1 and "2.5 GB available" in err, err
    assert err.count("still waiting for memory after") == 1 and "/usr/bin/time -l" in err, err  # once, with how to measure -m
    assert not list((tmp_path / "lane" / "queue").iterdir())


def test_a_job_waits_while_the_machine_pages_whatever_is_available(tmp_path):
    """2026-10-23: oscar showed 3 GB "available" (free + inactive) while it thrashed (3.9 GB swap, load 90, CPU 38 % idle).
    Paging (plat_swapping) holds a job however much is available, says why once, and the job runs when it stops."""
    swapping = tmp_path / "swapping"
    swapping.write_text("1\n")
    e = env(tmp_path, 8, SP2_LANE_GB="0.5") | {"SP2_PLAT_SWAPPING": "", "SP2_PLAT_SWAPPING_FILE": str(swapping)}
    job = subprocess.Popen(["sh", str(LANE), "1", "sh", "-c", f"touch {tmp_path}/ran"], env=e, stderr=subprocess.PIPE, text=True)
    rounds(queued(tmp_path, job, 1))
    assert job.poll() is None and not (tmp_path / "ran").exists(), "admitted while the machine pages"
    swapping.write_text("0\n")
    assert job.wait(10) == 0 and (tmp_path / "ran").exists()
    err = stderr(job)
    assert err.count("the machine is paging") == 1, err


@pytest.mark.parametrize("args", [[], ["0", "true"], ["x", "true"], ["2"], ["-m"], ["-m", "1"], ["-m", "x", "1", "true"], ["-m", "0", "1", "true"]])
def test_usage(tmp_path, args):
    """Bad arguments."""
    r = subprocess.run(["sh", str(LANE), *args], env=env(tmp_path, 2, SP2_LANE_GB="1"), capture_output=True)
    assert r.returncode == 2, r.stderr


def test_oscar_the_laptop_in_use_has_a_small_lane(tmp_path):
    """Heavy work lives on felix (tools/run.sh): on oscar the lane is SP2_OSCAR_SLOTS (4) at most; felix keeps all of its slots."""
    e = {k: v for k, v in env(tmp_path, 0, SP2_LANE_GB="0.5").items() if k != "SP2_LANE_SLOTS"}
    for machine, want in (("oscar", 4), ("felix", None)):
        r = subprocess.run(["sh", str(LANE), "1", "sh", "-c", "echo $SP2_WORKERS"], env=e | {"SP2_PLAT_MACHINE": machine}, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        slots = int(r.stderr.split("lane: ")[1].split(" of ")[1].split(" slots")[0])
        assert (slots == want) if want else (slots > 4), (machine, r.stderr)


def test_a_job_is_refused_before_it_starts_when_the_disk_is_under_the_floor(tmp_path):
    """#349: a job that fills the disk dies writing (ENOSPC) and is lost; under SP2_LANE_DISK_FLOOR_GB free it is refused at once, saying so."""
    mark = tmp_path / "ran"
    e = {**env(tmp_path, 20), "SP2_LANE_DISK_FLOOR_GB": "100000000"}  # more than any disk: always under it
    r = subprocess.run(["sh", str(LANE), "1", "touch", str(mark)], env=e, capture_output=True, text=True)
    assert r.returncode == 77 and "refused (exit 77, disk)" in r.stderr and not mark.exists(), r.stderr
    r = subprocess.run(["sh", str(LANE), "1", "touch", str(mark)], env={**e, "SP2_LANE_DISK_FLOOR_GB": "0"}, capture_output=True, text=True)
    assert r.returncode == 0 and mark.exists(), r.stderr


def _fake_python(tmp: Path, can_import: bool) -> Path:
    """A venv's python for the stages runner: it either imports hwc.ops or does not (a venv from before the hwc pin)."""
    venv = tmp / "fakevenv"
    (venv / "bin").mkdir(parents=True)
    py = venv / "bin" / "python"
    py.write_text(f'#!/bin/sh\n[ "$1" = -c ] && exit {0 if can_import else 1}\nexec {sys.executable} "$@"\n')
    py.chmod(0o755)
    return venv


@pytest.mark.parametrize("state", ["stale", "absent"])
def test_a_project_python_that_cannot_import_hwc_is_refused_with_the_remedy(tmp_path, state):
    """The stages record is never dropped silently: a stale venv (no hwc.ops) or none is refused (exit 78, `uv sync`), the job does not run."""
    venv = _fake_python(tmp_path, can_import=False) if state == "stale" else tmp_path / "no-such-venv"
    p = subprocess.run(
        ["sh", str(LANE), "1", "sh", "-c", f"touch {tmp_path}/ran"],
        env=env(tmp_path, 3, SP2_LANE_GB="0.5", UV_PROJECT_ENVIRONMENT=str(venv)),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p.returncode == 78 and "uv sync" in p.stderr and "hwc.ops" in p.stderr, p.stderr
    assert not (tmp_path / "ran").exists() and not list((tmp_path / "lane" / "queue").glob("*"))


def test_a_project_python_with_hwc_runs_the_job_in_stages_and_no_stages_is_explicit(tmp_path):
    venv = _fake_python(tmp_path, can_import=True)
    ok = subprocess.run(
        ["sh", str(LANE), "1", "sh", "-c", f"touch {tmp_path}/ran"],
        env=env(tmp_path, 3, SP2_LANE_GB="0.5", UV_PROJECT_ENVIRONMENT=str(venv)),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ok.returncode == 0 and (tmp_path / "ran").exists(), ok.stderr
    (tmp_path / "ran").unlink()
    bare = subprocess.run(
        ["sh", str(LANE), "1", "sh", "-c", f"touch {tmp_path}/ran"],
        env=env(tmp_path, 3, SP2_LANE_GB="0.5", UV_PROJECT_ENVIRONMENT=str(tmp_path / "no-such-venv"), SP2_NO_STAGES="1"),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert bare.returncode == 0 and (tmp_path / "ran").exists(), bare.stderr  # the explicit opt-out
