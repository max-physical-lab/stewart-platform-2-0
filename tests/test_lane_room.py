"""`lane.sh --room` (the admission's reads as a verdict, for tools/run.sh) and what the lane charges a running job on macOS: the larger of its RSS
and its phys_footprint (`ps rss` leaves out the compressed pages: posecheck workers held 1.5 GB, 1.3 GB of it compressed, and read lower)."""

import os
import subprocess
import time
from functools import partial
from pathlib import Path

from tests.lane_harness import env as lane_env, lockf_shim
from tests.waiting import path_appears
from tests.lane_harness import reaped  # noqa: F401 — autouse: the test's lanes are torn down at its end

env = partial(lane_env, slots=8, SP2_PLAT_AVAIL_GB="100", SP2_PLAT_SWAPUSED_MB="0", SP2_LANE_WATCH_IDLE_S="2")

ROOT = Path(__file__).resolve().parent.parent
LANE = ROOT / "tools" / "lane.sh"
PLAT = ROOT / "tools" / "plat.sh"
KB_GB = 1048576


def room(e: dict, n: int = 2, gb: str = "0.5") -> dict[str, float]:
    out = subprocess.run(["sh", str(LANE), "--room", "-m", gb, str(n)], env=e, capture_output=True, text=True, timeout=30).stdout.split()
    keys = ("fit", "score", "p", "gb", "n", "N", "spare", "queued", "unreal", "avail", "swapping")
    assert out[0] == "room" and len(out) == 12, out
    return dict(zip(keys, map(float, out[1:]), strict=True))


def job(tmp: Path, e: dict, n: int = 1, gb: str = "0.25") -> subprocess.Popen[str]:
    p = subprocess.Popen(
        ["sh", str(LANE), "-m", gb, str(n), "sh", "-c", f"touch {tmp}/up{n}; while [ ! -e {tmp}/go ]; do sleep 0.05; done"],
        env=e,
        stderr=subprocess.PIPE,
        text=True,
    )
    path_appears(tmp / f"up{n}", 20)
    return p


def test_a_free_lane_fits_and_a_short_one_says_how_many_gb_it_lacks(tmp_path):
    e = env(tmp_path)
    assert room(e) == {"fit": 1, "score": 0, "p": 2, "gb": 0.5, "n": 2, "N": 8, "spare": 8, "queued": 0, "unreal": 0, "avail": 100, "swapping": 0}
    r = room(e | {"SP2_PLAT_AVAIL_GB": "1.0"})  # floor 2 + the job's 1 GB − 1 available, and no lane job to give memory back: never (fit 2), 2 GB short
    assert r["fit"] == 2 and r["score"] == 2.0
    r = room(e | {"SP2_PLAT_AVAIL_GB": "100", "SP2_PLAT_SWAPPING": "1"})  # paging counts as having no memory: the floor + the job
    assert r["fit"] == 0 and r["score"] == 3.0 and r["swapping"] == 1  # (but it passes: not "never")


def test_a_request_that_fits_once_the_running_jobs_end_is_short_not_never(tmp_path):
    """fit 2 is only for a request no ending of lane jobs could admit: available + what the running jobs are charged < n/2 + floor."""
    e = env(tmp_path)
    running = job(tmp_path, e, 4, "0.5")  # (admitted with room) 2 GB charged: 1 + 2 = 3 = the floor 2 + the job's 1 GB: it fits when that job ends
    low = e | {"SP2_PLAT_AVAIL_GB": "1.0"}  # (the memory outside the lane went away)
    r = room(low)
    # 2 floor + 1 job + 2 charged beyond what they hold − 1 available = 4.0. The job holds its RSS as it starts, so "beyond what they hold" is a race of
    # ~0.1 GB at the instant of the reading (unreal = charge − RSS, tools/lane-mem.sh): the verdict is exact, the GB is within 0.25.
    assert r["fit"] == 0 and abs(r["score"] - 4.0) <= 0.25, r
    assert room(low, 3)["fit"] == 2  # 1.5 GB asked: 2 + 1.5 > 1 + 2
    (tmp_path / "go").touch()
    assert running.wait(20) == 0


def test_a_full_lane_with_a_waiter_scores_the_slots_it_lacks_and_starts_nothing(tmp_path):
    e = env(tmp_path)
    running = job(tmp_path, e, 8, "0.5")  # 8 processes × 0.5 GB = 8 slots: all of them
    waiter = subprocess.Popen(["sh", str(LANE), "-m", "0.5", "2", "true"], env=e, stderr=subprocess.DEVNULL)
    path_appears(tmp_path / "lane" / "queue", 5)
    for _ in range(100):
        if any((tmp_path / "lane" / "queue").iterdir()):
            break
        time.sleep(0.05)
    r = room(e)
    assert r["fit"] == 0 and r["spare"] == 0 and r["queued"] == 2
    assert r["score"] == 2.0  # (2 slots asked + 2 queued − 0 free) / 2 GB to free
    assert not any(tmp_path.glob("lane/jobs/*")) or len(list((tmp_path / "lane" / "jobs").iterdir())) == 1  # the reading registered nothing
    (tmp_path / "go").touch()
    assert running.wait(20) == 0 and waiter.wait(20) == 0


def test_a_running_job_is_charged_the_larger_of_its_rss_and_its_footprint(tmp_path):
    foot = tmp_path / "foot"
    foot.write_text("")
    e = env(tmp_path, SP2_PLAT_FOOT_FILE=str(foot))
    a = job(tmp_path, e)  # declares 1 slot (0.25 GB)
    (pid,) = (f.name for f in (tmp_path / "lane" / "jobs").iterdir())
    assert room(e)["spare"] == 7
    foot.write_text(f"{pid} {int(2.9 * KB_GB)}\n")  # 2.9 GB of footprint, resident or not, and the tree's small RSS: 6 slots charged, 5 beyond the declared
    assert room(e)["spare"] == 2
    foot.write_text(f"{pid} 1024\n")
    assert room(e)["spare"] == 7
    (tmp_path / "go").touch()
    assert a.wait(20) == 0


def fake_top(tmp: Path, rows: str) -> dict:
    (tmp / "bin").mkdir(exist_ok=True)
    (tmp / "bin" / "top").write_text(f"#!/bin/sh\necho x >> {tmp}/top-calls\ncat {tmp}/top-out\n")
    (tmp / "bin" / "top").chmod(0o755)
    (tmp / "top-calls").touch()  # created here, so a count of zero is a real zero (no top has run), not a missing file
    (tmp / "top-out").write_text(rows)
    lockf_shim(tmp / "bin")  # SP2_PLAT_OS=darwin below makes the lane name lockf(1)
    return {"PATH": f"{tmp}/bin:{os.environ['PATH']}", "SP2_PLAT_OS": "darwin"}


def test_plat_footprint_reads_tops_mem_column_in_kb(tmp_path):
    e = env(tmp_path) | fake_top(
        tmp_path, "Processes: 3 total\nDisks: 1/2G read\n\nPID    MEM\n10     2752K\n11     1451M\n12     1.5G+\n13     0B\n14     512K-\n"
    )
    out = subprocess.run(["sh", "-c", f". {PLAT}; plat_footprint"], env=e, capture_output=True, text=True).stdout.split("\n")
    assert out[:5] == ["10 2752", "11 1485824", "12 1572864", "13 0", "14 512"], out


def test_the_lane_reads_the_footprint_once_for_all_its_scans_within_the_ttl(tmp_path):
    """macOS path with a fake top: the job's footprint (2.9 GB, its RSS tiny) is charged; several readings within SP2_LANE_FOOT_TTL_S cost one top."""
    e = env(tmp_path, SP2_LANE_WATCH_TICK="600", SP2_LANE_FOOT_TTL_S="600") | fake_top(
        tmp_path, "PID    MEM\n"
    )  # (the watchdog and the guard read at their start, then rest)
    a = job(tmp_path, e)
    path_appears(tmp_path / "lane" / "memguard.log", 10)
    time.sleep(1)
    (pid,) = (f.name for f in (tmp_path / "lane" / "jobs").iterdir())
    (tmp_path / "top-out").write_text(f"PID    MEM\n{pid}  2.9G\n")
    (tmp_path / "lane" / "foot.snap").unlink(missing_ok=True)

    def calls() -> int:
        return (tmp_path / "top-calls").read_text().count("x")  # one "x" per top run (fake_top creates the file)

    before = calls()
    for _ in range(3):
        assert room(e)["spare"] == 2
    assert calls() == before + 1
    e |= {"SP2_LANE_FOOT_TTL_S": "0"}  # no cache: a top a scan, two scans a reading
    room(e)
    assert calls() == before + 1 + 2
    (tmp_path / "go").touch()
    assert a.wait(20) == 0


def test_the_machine_is_told_by_its_tailscale_address(tmp_path):
    (tmp_path / "bin").mkdir()
    for name, ip in (("oscar", "100.79.106.79"), ("felix", "100.118.39.104"), ("unknown", "192.168.1.5")):
        (tmp_path / "bin" / "ifconfig").write_text(f"#!/bin/sh\necho '\tinet {ip} netmask 0xffffffff'\n")
        (tmp_path / "bin" / "ifconfig").chmod(0o755)
        e = env(tmp_path) | {"PATH": f"{tmp_path}/bin:{os.environ['PATH']}"}
        assert subprocess.run(["sh", "-c", f". {PLAT}; plat_machine"], env=e, capture_output=True, text=True).stdout.strip() == name


def test_an_unreadable_process_list_is_fit_3_score_99_and_run_sh_reads_and_names_it(tmp_path):
    """Finding 1: with ps failing (a registered job makes the process list needed), the room line keeps its 12 fields and fit 3, score 99;
    tools/run.sh's own room() and shortof() (taken from the file) read it as unknown, named and ranked last, never as 1 GB short."""
    from tests.test_lane_mem_watchdog import start
    from tests.test_lane_psfail import ps_shim

    path, fail = ps_shim(tmp_path)
    e = lane_env(tmp_path, 8, SP2_PLAT_AVAIL_GB="100", SP2_LANE_GB="0.5", PATH=path)
    holder = start(tmp_path, "a", e)
    fail.touch()
    try:
        raw = subprocess.run(["sh", str(LANE), "--room", "-m", "0.5", "2"], env=e, capture_output=True, text=True, timeout=30).stdout
        fields = raw.split()
        assert fields[0] == "room" and len(fields) == 12, raw
        assert fields[1] == "3" and fields[2] == "99.0", raw
        run_sh = (ROOT / "tools" / "run.sh").read_text().splitlines()
        funcs = []
        for name in ("room", "shortof"):  # the two functions as the file has them (run.sh itself is not sourceable: it places the job)
            start_i = next(i for i, line in enumerate(run_sh) if line.startswith(f"{name}() {{"))
            end_i = run_sh.index("}", start_i + 1)  # (a function's closing brace is its own line)
            funcs.append("\n".join(run_sh[start_i : end_i + 1]))
        script = "\n".join(funcs) + '\nroom l "$RAW"; echo "$l_fit|$l_score|$l_gb"; shortof "$l_fit" "$l_score"\n'
        out = subprocess.run(["bash", "-c", script], env=os.environ | {"RAW": raw}, capture_output=True, text=True, timeout=30).stdout
        fit_score_gb, phrase = out.strip().splitlines()[0], out.strip().splitlines()[-1]
        assert fit_score_gb.split("|")[:2] == ["3", "99.0"], out
        assert "process list unreadable" in phrase and "full (" not in phrase, out
    finally:
        fail.unlink()
        (tmp_path / "go").touch()
        holder.wait(15)
