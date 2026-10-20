"""Admission that conserves work: CPU is a RATE the kernel time-slices (40 runnable processes on 32 cores lose no throughput, each just runs slower), memory is a CAPACITY
(exceeding it kills processes). r5-r7: held_idle 30 %, CPU busy 37-62 % with 70-80 jobs queued, slots reserved by jobs in serial phases while the cores idled. So a
guaranteed job is admitted on its charged memory and a soft cap on the processes forked (HARD = 3 x vCPU), the nominal slots (1.25 x vCPU) only for display and while a test
gate is about; the opportunistic tier asks no CPU either (tests/test_cloud_batch_opp.py). The KPI says how long jobs waited while the box's measured load was under its vCPUs.
8 vCPU / 20 GB stub box: 10 nominal slots, hard cap 24, lane share 17.1 GB."""

import json
import subprocess

from batch_driver import Batch, Run
from test_cloud_batch_cpu import _status, _warm

HARD = {"SP2_BATCH_HARD_PCT": "300"}


def _started(b):
    return [s[2] for s in b.starts()]


def _meta(b):
    return dict(kv.split("=") for kv in (b.run_dir() / "meta").read_text().split())


def _box(tmp_path):
    b = Batch(tmp_path)
    (b.tmp / "state" / "mem").write_text("20\n")
    return b


def test_guaranteed_jobs_start_above_the_nominal_slots_on_memory_alone_though_every_core_is_busy(tmp_path):
    """The cores burn 8 of 8 and the load is 8: the old rule (slots, then a CPU-room test) kept b and c out. Now only the memory and the hard cap (24) say no: d (8) would be 30."""
    b = _box(tmp_path)
    b.cpu(8)
    for name, n in (("a", 8), ("b", 8), ("c", 6), ("d", 8)):
        b.add("x", n, 30, name, "out", "--mem", "0.5")
    r = Run(b, env=HARD)
    r.step()
    assert _started(b) == ["a", "b", "c"], b.lines()  # at once: no gap, no reading needed
    st = _status(b)
    assert st["busy"] == "22" and st["slots"] == "10" and st["cap"] == "24" and st["over"] == "2", st  # b and c started above the nominal slots
    _warm(r, 4)
    assert _started(b) == ["a", "b", "c"]  # the cap is the cap
    r.finish("a")
    r.step(15)
    assert _started(b) == ["a", "b", "c", "d"]
    r.finish("b", "c", "d")
    r.drain(dt=15)
    assert _meta(b)["over_starts"] == "3" and _meta(b)["hard"] == "24"


def test_memory_is_still_the_capacity_whatever_room_the_cap_leaves(tmp_path):
    b = _box(tmp_path)
    b.cpu(0.5)
    for name in "ab":
        b.add("x", 2, 30, name, "out", "--mem", "5")  # 10 GB charged each: 20 > 17.1
    r = Run(b, env=HARD)
    r.step()
    _warm(r, 4)
    assert _started(b) == ["a"] and _status(b)["busy"] == "2"  # four cores idle, 22 of the 24 processes free: the memory refuses
    r.finish("a")
    r.step(15)
    assert _started(b) == ["a", "b"]
    r.finish("b")
    r.drain(dt=15)


def test_a_live_test_gate_brings_the_cap_back_to_the_nominal_slots_and_a_gone_one_lifts_it(tmp_path):
    """The gate's workers need the cores too: while one is live nothing is added above the nominal slots (10), the memory is the reserve; the batch goes on below."""
    b = _box(tmp_path)
    b.cpu(1)
    b.add("x", 8, 30, "a", "out", "--mem", "0.5")
    b.add("x", 8, 25, "b", "out", "--mem", "0.5")
    b.add("x", 2, 20, "c", "out", "--mem", "0.5")
    sleeper = subprocess.Popen(["sleep", "600"])
    try:
        (tmp_path / "state" / f"gate.{sleeper.pid}").write_text("1000000\n")
        r = Run(b, env=HARD)
        r.step()
        assert _started(b) == ["a", "c"] and _status(b)["cap"] == "10" and _status(b)["gates"] == "1", b.lines()  # c fits the 10 slots, b (8 more) does not
        r.step(15)
        assert _started(b) == ["a", "c"]
        sleeper.kill()
        sleeper.wait()
        r.step(15)
        assert _started(b) == ["a", "c", "b"] and _status(b)["cap"] == "24"
        r.finish("a", "b", "c")
        r.drain(dt=15)
    finally:
        sleeper.kill()


def test_the_opportunistic_tier_asks_no_cpu(tmp_path):
    """Every core busy and a load of 8 (under 2 x 8): the old CPU-room test refused; the measured memory alone admits (the thrash guard is in test_cloud_batch_opp.py)."""
    b = _box(tmp_path)
    b.cpu(8)
    b.mem_avail(18.0)
    b.add("x", 2, 30, "h", "out", "--mem", "8")
    b.add("x", 2, 20, "c", "out", "--mem", "3")
    b.add("x", 3, 5, "w", "out", "--mem", "6")  # the starved head: wider than c, runs only alone
    r = Run(b, env={"SP2_BATCH_OPP_RAMP_S": "0"})
    r.step()
    _warm(r, 3)
    assert "c" in _started(b) and [ln for ln in b.lines() if ln.startswith("O ")] == ["O c"], b.lines()
    r.finish("h", "c")
    r.drain(dt=15, finishing=True)


def test_the_kpi_counts_the_time_jobs_waited_while_the_measured_load_was_under_the_vcpus(tmp_path):
    """The number to judge by (not slot-based): C is stuck behind H's charged memory (it is the starved head: never opportunistic) while the box's load is 1, then 12."""
    b = _box(tmp_path)
    b.cpu(1)
    b.mem_avail(18.0)
    b.add("x", 2, 30, "h", "out", "--mem", "8")
    b.add("x", 2, 20, "c", "out", "--mem", "3")
    r = Run(b)
    r.step()
    _warm(r, 8)  # two minutes at a load of 1 with C queued
    b.load(12)
    _warm(r, 8)  # two more at 12 (over the 8 vCPUs)
    r.finish("h")
    r.step(15)
    r.finish("c")
    r.drain(dt=15)
    m = _meta(b)
    queued, low = int(m["queued_s"]), int(m["lowload_s"])
    assert queued >= 240 and 100 <= low <= queued - 90, m
    k = json.loads((tmp_path / "out" / "kpi.jsonl").read_text().splitlines()[-1])
    assert 0 < k["idle_with_work_load_pct"] < 70 and 1 < k["mean_load"] < 12, k
    assert "load under the vCPUs while jobs waited" in b.summary().read_text()
