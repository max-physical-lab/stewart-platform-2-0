"""The box's lane (SP2_LANE_MEMGB, set by tools/cloud-job.sh) counts memory: half-GB slots of the RAM its jobs may hold, a process takes its GB
(-m) or its share of the vCPUs, whichever is more, so a gate and the batch's jobs together never hold more than the RAM, and a job that does
not fit waits. SP2_LANE_PRIO orders the waiting jobs (a gate before the batch's), never stops a running one."""

import os
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LANE = ROOT / "tools" / "lane.sh"


def env(tmp: Path, memgb: int = 4, **extra: str) -> dict:
    e = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")}
    return e | {"SP2_LANE_MAIN": "1", "SP2_ON_BOX": "1", "SP2_LANE_CPU": "1", "SP2_LANE_MEMGB": str(memgb), "SP2_LANE_DIR": str(tmp / "lane"),
                "SP2_LANE_OLD": str(tmp / "old"), "SP2_LANE_LEGACY": str(tmp / "heavy.lock")} | extra


def lane(tmp: Path, gb: str, n: int, cmd: str, memgb: int = 4, **extra: str) -> subprocess.Popen:
    return subprocess.Popen(["sh", str(LANE), "-m", gb, str(n), "sh", "-c", cmd], env=env(tmp, memgb, **extra), stderr=subprocess.PIPE, text=True)


def err(p: subprocess.Popen) -> str:
    assert p.stderr
    return p.stderr.read()


def until(p: Path, timeout: float = 15) -> None:
    end = time.monotonic() + timeout
    while not p.exists():
        assert time.monotonic() < end, f"{p.name} never appeared"
        time.sleep(0.05)


def test_the_gb_of_a_process_sets_the_slots_it_takes_not_the_vcpus(tmp_path):
    """4 GB = 8 slots. A process of 2 GB takes 4: two run together, the third waits for one of them."""
    go = tmp_path / "go"
    hold = f"touch {tmp_path}/$1; while [ ! -e {go} ]; do sleep 0.05; done"
    a, b = (lane(tmp_path, "2", 1, hold.replace("$1", x)) for x in "ab")
    until(tmp_path / "a")
    until(tmp_path / "b")
    c = lane(tmp_path, "2", 1, f"touch {tmp_path}/c")
    time.sleep(3)
    assert not (tmp_path / "c").exists(), "three 2-GB processes ran in 4 GB"
    go.touch()
    assert a.wait(15) == b.wait(15) == c.wait(15) == 0
    assert "waiting for 4 of 8 slots" in err(c)


def test_a_light_process_takes_at_least_its_share_of_the_vcpus(tmp_path):
    """0.1 GB would be one slot; the lane's floor is 2 processes a vCPU (here 8 slots over twice the vCPUs of this machine, rounded up)."""
    p = lane(tmp_path, "0.1", 2, "true")
    assert p.wait(15) == 0
    n = int(err(p).split("lane: ")[1].split(" of ")[0])
    assert n >= 2  # (2 processes x at least one slot)


def test_a_job_wider_than_the_lane_runs_with_the_processes_that_fit(tmp_path):
    p = lane(tmp_path, "1", 10, f"echo $SP2_WORKERS > {tmp_path}/w")  # 10 x 2 slots in 8
    assert p.wait(15) == 0
    assert (tmp_path / "w").read_text().strip() == "4" and "do not fit the lane" in err(p)


def test_a_gate_waiting_goes_before_batch_jobs_waiting_but_stops_no_one(tmp_path):
    """The lane is full. A filler (3) queues first, a gate (0) after it: when the lane frees the gate runs first. The running job was never touched."""
    go, order = tmp_path / "go", tmp_path / "order"
    running = lane(tmp_path, "4", 1, f"touch {tmp_path}/r; while [ ! -e {go} ]; do sleep 0.05; done; echo running-done >> {order}")
    until(tmp_path / "r")
    filler = lane(tmp_path, "4", 1, f"echo filler >> {order}", SP2_LANE_PRIO="3")
    time.sleep(1.5)  # queued first
    gate = lane(tmp_path, "4", 1, f"echo gate >> {order}; sleep 1", SP2_LANE_PRIO="0")
    time.sleep(1.5)
    assert not order.exists()  # nobody was admitted or stopped meanwhile
    go.touch()
    assert all(p.wait(30) == 0 for p in (running, gate, filler))
    assert order.read_text().split() == ["running-done", "gate", "filler"]
