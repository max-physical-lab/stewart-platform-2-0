"""Which opportunistic job the batch stops, and when (tools/cloud-batch-opp.sh opp_guard). Live evidence (batch 104233Z): one test gate was live for a few minutes and the rule "a gate is live:
stop the newest opportunistic job" fired every tick until ALL of them were gone (cs4, cs3, cs2 at 1044/1092/1150 s, cs5 to the low-water stop): ~12 vCPU-hours thrown away for a gate the box
had memory for. Now a gate stops one only while the measured available memory is below what it still has to take plus the reserve, at most one per 60 s, and the victim is the job with the
LEAST SUNK work (elapsed x n), never one within 10 % of its estimate from done. 8 vCPU / 20 GB box (lane share 17.1 GB, reserve 2.6 GB), 18 GB available; the fake clock moves 15 s a tick.
H holds the charge (guaranteed); W is the starved head (n=5, runs alone); the others start opportunistically one gap (20 s) apart: C at t=30, D at 60, E at 90 (longest estimate first)."""

import json
import subprocess

from batch_driver import T0, Batch, Run, _dead
from test_cloud_batch_opp import _meta

GB = 1024


def _box(tmp_path, jobs, avail=18.0):
    b = Batch(tmp_path)
    (b.tmp / "state" / "mem").write_text("20\n")
    b.cpu(1.0)
    b.mem_avail(avail)
    b.env["SP2_BATCH_OPP_RAMP_S"] = "0"  # (the guaranteed jobs' ramp guard has its own test)
    b.add("x", 2, 30, "h", "out", "--mem", "8")
    b.add("x", 5, 5, "w", "out", "--mem", "6")
    for n, est, name, mem in jobs:
        b.add("x", n, est, name, "out", "--mem", mem)
    return b, Run(b)


def _until(r, secs):  # tick on until `secs` after the start (the first tick is the start itself)
    if r.n == 0:
        r.step()
    while r.t - T0 < secs:
        r.step(15)


def _gate(b, r, need_mb):  # a test gate on its way: its marker (start epoch, the memory it will hold) under a live pid
    sleeper = subprocess.Popen(["sleep", "600"])
    (b.tmp / "state" / f"gate.{sleeper.pid}").write_text(f"{r.t} {need_mb}\n")
    return sleeper


def _stopped(r, *names):
    for n in names:
        r.until(lambda n=n: bool(r._pids(n)) and all(_dead(p) for p in r._pids(n)), f"{n} to be stopped")


def _alive(r, *names):
    return all(r._pids(n) and not any(_dead(p) for p in r._pids(n)) for n in names)


def _finish_all(b, r, names):
    for n in names:
        (b.state / f"finish.{n}").write_text("0\n")
    return r.drain(dt=15)


def test_a_gate_the_box_has_memory_for_stops_nothing(tmp_path):
    names = ("h", "w", "c", "d", "e")
    b, r = _box(tmp_path, [(2, 20, "c", "3"), (2, 15, "d", "3"), (1, 2, "e", "3")])
    gate = None
    try:
        _until(r, 90)
        assert _alive(r, "c", "d", "e")
        gate = _gate(b, r, 8 * GB)  # 8 GB + 2.6 GB reserve = 10.6 < 18 GB available
        for _ in range(8):  # two minutes of gate
            r.step(15)
        assert _alive(r, "c", "d", "e")
        gate.kill()
        gate.wait()
        out = _finish_all(b, r, names)
        assert "stopping" not in out and _meta(b)["opp_stops"] == "0" and _meta(b)["opp_kills"] == "0", out
    finally:
        if gate:
            gate.kill()


def test_a_gate_short_of_memory_stops_exactly_one_the_least_sunk_and_spares_the_near_done_one(tmp_path):
    names = ("h", "w", "c", "d", "e")
    b, r = _box(tmp_path, [(2, 20, "c", "3"), (2, 15, "d", "3"), (1, 2, "e", "3")])
    gate = None
    try:
        _until(r, 198)  # C has run 168 s (x2 = 336), D 138 (x2 = 276), E 108 of its 120 s (x1 = 108: the least sunk, but at 90 % of its estimate)
        assert _alive(r, "c", "d", "e")
        gate = _gate(b, r, 17 * GB)  # 17 GB + 2.6 GB reserve = 19.6 > 18 GB available
        r.step(15)
        _stopped(r, "d")
        assert _alive(r, "c", "e")  # D, not E (near done) and not C (more sunk)
        b.mem_avail(19.8)  # D's memory is back: the gate has room now
        for _ in range(6):
            r.step(15)
        assert _alive(r, "c", "e")  # still exactly one
        gate.kill()
        gate.wait()
        (b.state / "finish.d").write_text("0\n")
        r.until(lambda: all(_dead(p) for p in r._pids("d")), "d to be gone")
        out = _finish_all(b, r, names)
        assert "a test gate is live" in out and "stopping j4 (opportunistic, the least sunk work: " in out and out.count("stopping") == 1, out
        m = _meta(b)
        assert m["opp_stops"] == "1" and m["opp_kills"] == "1" and int(m["opp_lost_gate_s"]) == int(m["opp_lost_s"]) > 0 and m["opp_lost_low_s"] == m["opp_lost_oom_s"] == "0", m
        k = json.loads((tmp_path / "out" / "kpi.jsonl").read_text().splitlines()[-1])
        assert k["opp_lost_gate_vcpu_h"] > 0 and k["opp_lost_low_vcpu_h"] == k["opp_lost_oom_vcpu_h"] == 0, k
    finally:
        if gate:
            gate.kill()


def test_the_victim_is_the_least_sunk_work_not_the_newest_start(tmp_path):
    names = ("h", "w", "c", "d")
    b, r = _box(tmp_path, [(2, 20, "c", "3"), (4, 15, "d", "2")])  # D is newer, but 4 wide: C (older, 2 wide) has sunk less
    gate = None
    try:
        _until(r, 90)
        assert _alive(r, "c", "d")
        gate = _gate(b, r, 17 * GB)
        r.step(15)
        _stopped(r, "c")
        assert _alive(r, "d")
        gate.kill()
        gate.wait()
        (b.state / "finish.c").write_text("0\n")
        out = _finish_all(b, r, names)
        assert "stopping j3 (opportunistic, the least sunk work: " in out, out
    finally:
        if gate:
            gate.kill()


def test_a_gate_that_stays_short_stops_at_most_one_job_a_minute(tmp_path):
    names = ("h", "w", "c", "d", "e")
    b, r = _box(tmp_path, [(2, 20, "c", "3"), (2, 15, "d", "3"), (1, 14, "e", "3")])  # (E has 14 minutes to go: nothing is spared)
    gate = None
    try:
        _until(r, 90)
        gate = _gate(b, r, 17 * GB)  # the reading stays at 18 GB: the gate stays short
        r.step(15)
        _stopped(r, "e")  # the least sunk
        for _ in range(3):  # 45 s on: no second stop
            r.step(15)
        assert _alive(r, "c", "d")
        r.step(15)  # 60 s after the first
        _stopped(r, "d")
        assert _alive(r, "c")
        gate.kill()
        gate.wait()
        for n in ("d", "e"):
            (b.state / f"finish.{n}").write_text("0\n")
        out = _finish_all(b, r, names)
        assert out.count("stopping") == 2 and _meta(b)["opp_stops"] == "2", out
    finally:
        if gate:
            gate.kill()


def test_every_candidate_near_done_means_no_stop(tmp_path):
    names = ("h", "w", "c")
    b, r = _box(tmp_path, [(2, 2, "c", "3")])  # C's estimate is 120 s
    gate = None
    try:
        _until(r, 150)  # C started at t = 30: 120 s run, past 90 % of its estimate
        assert _alive(r, "c")
        gate = _gate(b, r, 17 * GB)
        for _ in range(3):
            r.step(15)
        assert _alive(r, "c")
        gate.kill()
        gate.wait()
        out = _finish_all(b, r, names)
        assert "stopping" not in out and _meta(b)["opp_stops"] == "0", out
    finally:
        if gate:
            gate.kill()


def test_a_gate_marker_without_a_memory_figure_is_taken_to_need_the_gates_share(tmp_path):
    """An old-format marker (only the start epoch): the share the budget leaves the gates (the lane share less the 0.8 kept for the batch = 3.4 GB) plus the reserve, 6 GB: 18 GB available is plenty."""
    b, r = _box(tmp_path, [(2, 20, "c", "3")])
    gate = subprocess.Popen(["sleep", "600"])
    try:
        _until(r, 60)
        (b.tmp / "state" / f"gate.{gate.pid}").write_text(f"{r.t}\n")
        for _ in range(4):
            r.step(15)
        assert _alive(r, "c")
        gate.kill()
        gate.wait()
        out = _finish_all(b, r, ("h", "w", "c"))
        assert "stopping" not in out, out
    finally:
        gate.kill()
