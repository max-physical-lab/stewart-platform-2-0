"""tools/lane.sh: the request it hands to jobdesk (processes, GB, priority), the job's own shell that lanewatch finds, the grant a
job inside a job runs in, and the refusals that are this project's (disk, project python, no jobdesk). Admission, the memory guard and the
queue are jobdesk's, tested in its own repo; here it is tests/fake_jobdesk.sh."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.lane_harness import env as lane_env, jobdesk_calls

ROOT = Path(__file__).resolve().parent.parent
LANE = ROOT / "tools" / "lane.sh"


def env(tmp: Path, **extra: str) -> dict:
    """The stage jobs go under tmp (never the checkout's design/out: #320)."""
    return lane_env(tmp, **({"SP2_STAGES_DIR": str(tmp / "stages")} | extra))


def lane(tmp: Path, *args: str, cwd: Path = ROOT, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["sh", str(LANE), *args], env=env(tmp, **extra), cwd=cwd, capture_output=True, text=True, timeout=60)


def handed(tmp: Path) -> str:
    """The one `jobdesk exec` call."""
    (call,) = (c for c in jobdesk_calls(tmp) if c.startswith("exec "))
    return call


@pytest.mark.parametrize(
    ("args", "extra", "want"),
    [
        (["-m", "1.5", "2"], {}, "-c 2 -m 3 --prio 0"),
        (["2"], {"SP2_LANE_GB": "0.5", "SP2_LANE_PRIO": "0"}, "-c 2 -m 1 --prio 1"),
        (["-m", "0.5", "1"], {"SP2_LANE_PRIO": "3"}, "-c 1 -m 0.5 --prio -2"),
    ],
)
def test_processes_gb_and_priority_reach_jobdesk_with_the_command_as_asked(tmp_path, args, extra, want):
    r = lane(tmp_path, *args, "sh", "-c", "echo $SP2_LANE_REQUEST; exit 7", **extra)
    assert r.returncode == 7, r.stderr  # the job's own status
    gb = args[1] if args[0] == "-m" else extra["SP2_LANE_GB"]
    assert r.stdout.split("\n")[0] == f"{gb} {args[-1]}"
    call = handed(tmp_path)
    assert call.startswith(f"exec {want} --as=sh -c echo $SP2_LANE_REQUEST; exit 7 -- "), call


def test_the_jobs_shell_carries_the_mark_lanewatch_looks_for(tmp_path):
    r = lane(tmp_path, "-m", "0.5", "1", "sh", "-c", "ps -o command= -p $PPID")
    assert r.returncode == 0 and f"{tmp_path}/lane/job" in handed(tmp_path), (r.stdout, r.stderr)


def test_the_callers_checkout_sets_the_default_gb(tmp_path):
    """1 GB a process where HEAD has plant/visual.py (the plant without the visual meshes), else 3: an older branch, or not a checkout."""
    bare = tmp_path / "bare"
    bare.mkdir()
    has = subprocess.run(["git", "cat-file", "-e", "HEAD:plant/visual.py"], cwd=ROOT).returncode == 0
    for cwd, gb in ((ROOT, 1 if has else 3), (bare, 3)):
        (tmp_path / "calls").unlink(missing_ok=True)
        assert lane(tmp_path, "2", "true", cwd=cwd).returncode == 0
        assert f"-c 2 -m {2 * gb} " in handed(tmp_path), (cwd, jobdesk_calls(tmp_path))


@pytest.mark.parametrize(("args", "workers", "gb"), [(["-m", "1", "9"], "4", "4"), (["-m", "5", "1"], "1", "4")])
def test_a_job_larger_than_the_mac_runs_with_the_processes_that_fit(tmp_path, args, workers, gb):
    (tmp_path / "max").write_text("4")
    r = lane(tmp_path, *args, "true")
    assert r.returncode == 0 and "do not fit this Mac" in r.stderr, r.stderr
    assert f"-c {workers} -m {gb} " in handed(tmp_path)


def test_a_lane_inside_a_lane_job_runs_in_its_grant_with_no_second_admission(tmp_path):
    """11-30: test:changed under a lane job asked for more than its parent held and waited for that parent for good."""
    r = lane(tmp_path, "-m", "2.9", "2", "sh", "-c", "echo $SP2_WORKERS $SP2_LANE_HELD", SP2_LANE_HELD="4")
    assert r.returncode == 0 and r.stdout.strip() == "1 4", (r.stdout, r.stderr)
    assert "inside a lane job's grant" in r.stderr and jobdesk_calls(tmp_path) == []


def test_a_lane_inside_a_job_runs_no_more_processes_than_the_job_has_cores(tmp_path):
    """#877, 12-13: a job granted 2 cores built with 4 workers (build_cmd's `lane.sh 4`), and REAL balance trials beside it overran.
    Both pool sizings read what the lane hands down."""
    sizes = "from core import procpool; from space import cores; print(procpool.size(8), cores.workers())"
    r = lane(tmp_path, "-m", "0.5", "4", sys.executable, "-c", sizes, SP2_LANE_HELD="8", SP2_WORKERS="2", PYTHONPATH=str(ROOT))
    assert r.returncode == 0 and r.stdout.split() == ["2", "2"], (r.stdout, r.stderr)


def test_a_prange_kernel_inside_a_job_runs_on_as_many_threads_as_the_job_has_cores(tmp_path):
    """User 12-13 (oversubscription): numba sizes its threads by the machine, so a 2-core job ran a parallel kernel on every core."""
    kernel = """
import numpy as np
from numba import get_thread_id, njit, prange

@njit(parallel=True)
def ids(n):
    out = np.zeros(n, np.int64)
    for i in prange(n):
        out[i] = get_thread_id()
    return out

print(len(set(ids(100_000))))
"""
    r = lane(tmp_path, "-m", "0.5", "2", sys.executable, "-c", kernel, SP2_LANE_HELD="8")
    assert r.returncode == 0 and r.stdout.strip() == "2", (r.stdout, r.stderr)


@pytest.mark.parametrize(("fit", "line"), [("1 0.00", "room 1 0.00 2 0.5"), ("0 3.50", "room 0 3.50 2 0.5")])
def test_room_is_one_line_from_jobdesk_and_starts_nothing(tmp_path, fit, line):
    (tmp_path / "fit").write_text(fit + "\n")
    r = lane(tmp_path, "--room", "-m", "0.5", "2")
    assert r.returncode == 0 and r.stdout.strip() == line, r.stderr
    assert jobdesk_calls(tmp_path) == ["fit -c 2 -m 1"]


@pytest.mark.parametrize("args", [[], ["0", "true"], ["x", "true"], ["2"], ["-m"], ["-m", "1"], ["-m", "x", "1", "true"], ["1", "-m", "1", "true"]])
def test_usage(tmp_path, args):
    r = lane(tmp_path, *args, SP2_LANE_GB="1")
    assert r.returncode == 2, r.stderr


def test_without_jobdesk_a_mac_refuses_and_linux_runs_the_command(tmp_path):
    """A silent bare run on a Mac would be the job nobody sees; a CI or cloud box runs one job and has nothing to queue."""
    none = str(tmp_path / "none")
    r = lane(tmp_path, "1", "touch", str(tmp_path / "ran"), SP2_PLAT_OS="darwin", SP2_JOBDESK=none, SP2_NO_STAGES="1")
    assert r.returncode == 78 and "install.sh" in r.stderr and not (tmp_path / "ran").exists(), r.stderr
    r = lane(tmp_path, "1", "touch", str(tmp_path / "ran"), SP2_PLAT_OS="linux", SP2_JOBDESK=none, SP2_NO_STAGES="1")
    assert r.returncode == 0 and (tmp_path / "ran").exists(), r.stderr


def test_a_job_is_refused_before_it_starts_when_the_disk_is_under_the_floor(tmp_path):
    """#349: a job that fills the disk dies writing (ENOSPC) and is lost."""
    mark = tmp_path / "ran"
    r = lane(tmp_path, "1", "touch", str(mark), SP2_LANE_DISK_FLOOR_GB="100000000")  # more than any disk
    assert r.returncode == 77 and "refused (exit 77, disk)" in r.stderr and not mark.exists(), r.stderr
    r = lane(tmp_path, "1", "touch", str(mark), SP2_LANE_DISK_FLOOR_GB="0")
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
    venv = _fake_python(tmp_path, can_import=False) if state == "stale" else tmp_path / "no-such-venv"
    r = lane(tmp_path, "1", "touch", str(tmp_path / "ran"), UV_PROJECT_ENVIRONMENT=str(venv))
    assert r.returncode == 78 and "uv sync" in r.stderr and "hwc.ops" in r.stderr, r.stderr
    assert not (tmp_path / "ran").exists() and jobdesk_calls(tmp_path) == []
    r = lane(tmp_path, "1", "touch", str(tmp_path / "ran"), UV_PROJECT_ENVIRONMENT=str(venv), SP2_NO_STAGES="1")
    assert r.returncode == 0 and (tmp_path / "ran").exists(), r.stderr  # the explicit opt-out


HANDOVER = ("lane.sh", "plat.sh", "lane-lib.sh")


@pytest.mark.parametrize("stale", [*HANDOVER, None])
def test_a_stale_copy_of_a_lane_file_hands_over_to_main(tmp_path, stale):
    """A branch's tools/ beside main's: each lane.sh marks that it ran (#314: the hand-over is said, never silent)."""
    mark = tmp_path / "mark"
    main, branch = tmp_path / "project" / "max-physical-lab" / "stewart-platform-2-0" / "tools", tmp_path / "branch"
    for d in (main, branch):
        d.mkdir(parents=True)
        for f in HANDOVER:
            shutil.copy(ROOT / "tools" / f, d / f)
        (d / "lane.sh").write_text((d / "lane.sh").read_text().replace("set -u\n", f'set -u\necho "$0" >> {mark}\n', 1))
    if stale:
        with (branch / stale).open("a") as f:
            f.write("# a stale copy\n")
    e = {k: v for k, v in env(tmp_path).items() if k != "SP2_LANE_MAIN"} | {"HOME": str(tmp_path), "SP2_NO_STAGES": "1"}
    r = subprocess.run(["sh", str(branch / "lane.sh"), "1", "true"], env=e, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    ran = mark.read_text().split()
    assert ran[0] == str(branch / "lane.sh") and (str(main / "lane.sh") in ran) == (stale is not None), ran
    assert (f"lane: {stale} differs from the main checkout's" in r.stderr) == (stale is not None), r.stderr
