"""The preemptible tier (tools/cloud-batch-opp.sh). A job is charged its peak memory for its whole run, but a heavy one spends most of it far below (rq-b2: charged 51.6 of
54.7 GB, at 2 GB and 1.2 cores for tens of minutes) and the box idled behind the charge. A job the normal rules refuse for the CHARGED memory starts opportunistically when the
box MEASURES memory room (used + the ramping guaranteed jobs' charge + the job's charge + a reserve within the lane's share; no CPU condition, only a thrash guard on the
load); it is outside the books of the
guaranteed jobs, the kernel's first victim, and a job the box took back is requeued, not failed. 8 vCPU / 20 GB box: 10 slots, cap 20 charged, lane share 17.1 GB.
H (n=2, 8 GB a process = 16 GB charged) holds the charge; C (n=2, 3 GB = 6 GB) does not fit beside it by charge, though the box is nearly empty. W (n=C+1, 24 GB
charged: it runs only alone) is the starved head: the widest job that has not fit for 2+ ticks is never opportunistic, so C is only a candidate because W is wider."""

import json
import subprocess

from batch_driver import Batch, Run, _dead
from test_cloud_batch_cpu import _status, _warm


def _box(tmp_path, avail=18.0, cores=1.0, c_n=2, c_mem="3", env=None, extra=(), head=True, load=None, ramp=0):
    b = Batch(tmp_path)
    if load is not None:
        b.load(load)
    (b.tmp / "state" / "mem").write_text("20\n")
    b.cpu(cores)
    b.mem_avail(avail)
    b.env["SP2_BATCH_OPP_RAMP_S"] = str(ramp)  # (0 but in the ramp tests; the others start the opportunistic job beside a job that has long peaked)
    b.add("x", 2, 30, "h", "out", "--mem", "8")
    b.add("x", c_n, 20, "c", "out", "--mem", c_mem)
    if head:
        b.add("x", c_n + 1, 5, "w", "out", "--mem", "6")  # the head: wider than C, its charge fits only alone
    for n, est, name, mem in extra:
        b.add("x", n, est, name, "out", "--mem", mem)
    return b, Run(b, env=env)


def _opp(b):
    return [ln.split()[1] for ln in b.lines() if ln.startswith("O ")]


def _started(b):
    return [s[2] for s in b.starts()]


def _meta(b):
    return dict(kv.split("=") for kv in (b.run_dir() / "meta").read_text().split())


def _end(b, r, cmd, rc=0):  # a run that was killed wrote no end line: wait for its process, not for the line
    (b.state / f"finish.{cmd}").write_text(f"{rc}\n")
    r.until(lambda: bool(r._pids(cmd)) and all(_dead(p) for p in r._pids(cmd)), f"{cmd} to be gone")


def test_a_job_the_charge_refuses_starts_on_the_measured_room_and_is_outside_the_books(tmp_path):
    b, r = _box(tmp_path)
    r.step()
    assert _started(b) == ["h"] and _opp(b) == []  # H fits; C: 16 + 6 GB charged > 17.1, and H started this very tick (the gap)
    r.step(15)
    assert _started(b) == ["h"]  # t = 15 s: the gap is 20 s (the probe runs every 10)
    r.step(15)  # t = 30 s: 2 of 20 GB used: 2 + 6 + 2.6 (the reserve) <= 17.1, whatever the cores do
    assert _started(b) == ["h", "c"] and _opp(b) == ["c"], b.lines()
    st = _status(b)
    assert st["opp"] == "1" and st["busy"] == "4" and st["memmb"] == "16000" and st["over"] == "0", st  # in busy, not in the charged memory
    r.finish("h", "c")
    out = r.drain(dt=15, finishing=True)
    assert "j2 started opportunistically" in out and "j3 started opportunistically" not in out, out  # (W, the head, is never one)
    assert _meta(b)["opp_starts"] == "1" and _meta(b)["opp_kills"] == "0"
    k = json.loads((tmp_path / "out" / "kpi.jsonl").read_text().splitlines()[-1])
    assert k["opp_starts"] == 1 and k["opp_kills"] == 0 and k["opp_lost_vcpu_h"] == 0.0, k


def test_the_opportunistic_job_does_not_hold_the_guaranteed_ones_back(tmp_path):
    """C (opportunistic, n=4) is not in the slot test of a guaranteed job: G (n=8) fits the 10 slots once H is gone though busy shows 12."""
    b, r = _box(tmp_path, c_n=4, c_mem="1.5", extra=[(2, 40, "k", "0.1")])  # K: a second guaranteed job, so G is not the "alone on the box" exception
    r.step()
    _warm(r, 4)
    assert _opp(b) == ["c"]
    b.add("x", 8, 25, "g", "out", "--mem", "0.2")  # 1.6 GB charged
    r.finish("h")
    r.step(15)  # t = 75: the gap since C's start rules an over-the-slots start out, so only the slot test is left
    assert _started(b) == ["k", "h", "c", "g"] and _opp(b) == ["c"]  # g is a guaranteed start: 2 + 8 <= 10 (6 + 8 had the opportunistic job counted)
    r.finish("c", "g", "k")
    r.drain(dt=15, finishing=True)


def test_nothing_starts_opportunistically_without_room_or_with_a_reason_to_wait(tmp_path):
    cases = {
        "stale": {},
        "memory": dict(avail=4.0),  # 16 GB used: 16 + 6 + 2.6 > 17.1
        "thrash": dict(load=17),  # the mean runnable load 17 >= 2 x 8 vCPU: time-slicing would thrash
        "gap": dict(gap=True),  # H started this tick, C is the next candidate 15 s later: the gap is 20 s
        "cap": dict(c_n=20, c_mem="0.1"),  # 2 + 20 > the cap of 20 charged (2 GB charged: it is the cap, not the memory, that says no)
    }
    for name, kw in cases.items():
        sub = tmp_path / name
        sub.mkdir()
        gap = kw.pop("gap", False)
        b, r = _box(sub, **kw)
        r.step()
        if name == "stale":
            (b.state / "cpu.off").write_text("")  # the readings stop after the first one
            r.step(35)  # t = 35: the newest is 35 s old
            _warm(r, 4)
        elif gap:
            r.step(15)  # t = 15 only
        else:
            _warm(r, 8)
        assert _started(b) == ["h"] and _opp(b) == [], (name, b.lines())
        r.finish("h")
        r.drain(dt=15, finishing=True)


def _gate_run(tmp_path, need_mb):
    b, r = _box(tmp_path, env={"SP2_GATE_HOLD_S": "30"})
    sleeper = subprocess.Popen(["sleep", "600"])
    (tmp_path / "state" / f"gate.{sleeper.pid}").write_text(f"1000000 {need_mb}\n")
    r.step()
    r.step(31)
    r.step(15)  # past the hold: H starts by slots and charge
    _warm(r, 8)
    return b, r, sleeper


def test_a_test_gate_short_of_memory_keeps_it_out_and_the_gate_going_lets_it_in(tmp_path):
    """A live gate's need is in the opportunistic memory sum: a gate that needs most of the box keeps C out until it goes."""
    b, r, sleeper = _gate_run(tmp_path, 60000)
    try:
        assert _started(b) == ["h"] and _opp(b) == []
        sleeper.kill()
        sleeper.wait()
        r.step(15)  # the gate is gone, the readings are fresh: C goes in at once
        assert _started(b) == ["h", "c"] and _opp(b) == ["c"]
        r.finish("h", "c")
        r.drain(dt=15, finishing=True)
    finally:
        sleeper.kill()


def test_a_test_gate_with_room_beside_it_does_not_keep_it_out(tmp_path):
    """A gate is not a hold (10-20: gates capped the batch at SLOTS and refused every opportunistic start, the box idled at 2 cores behind one tail):
    with the gate's need in the sum and room left, C starts beside it."""
    b, r, sleeper = _gate_run(tmp_path, 100)
    try:
        assert _started(b) == ["h", "c"] and _opp(b) == ["c"]
        r.finish("h", "c")
        r.drain(dt=15, finishing=True)
    finally:
        sleeper.kill()


def test_no_start_inside_the_gap_after_the_last_start(tmp_path):
    b, r = _box(tmp_path, extra=[(2, 10, "d", "3")])
    r.step()
    _warm(r, 2)  # t = 30: C is let in (est 20 min before D's 10)
    assert _opp(b) == ["c"]
    r.step(10)  # t = 40: D would fit the room, but C is only 10 s old (the gap is 20 s)
    assert _opp(b) == ["c"]
    r.step(15)  # t = 55
    assert _opp(b) == ["c", "d"]
    r.finish("h", "c", "d")
    r.drain(dt=15, finishing=True)


def test_a_guaranteed_job_is_never_started_opportunistically_when_it_fits_normally(tmp_path):
    b = Batch(tmp_path)
    (b.tmp / "state" / "mem").write_text("20\n")
    b.cpu(1.0)
    b.mem_avail(18.0)
    for name in "abc":
        b.add("x", 2, 20, name, "out", "--mem", "1")  # 2 GB charged each: fits
    b.add("x", 8, 20, "wide", "out", "--mem", "0.1")  # the nominal slots are full but the charge fits: a guaranteed start above them, not an opportunistic one
    r = Run(b, env={"SP2_BATCH_HARD_PCT": "300"})
    r.step()
    _warm(r, 6)
    assert len(_started(b)) == 4 and _opp(b) == [] and _status(b)["over"] == "1" and _status(b)["opp"] == "0"
    r.finish("a", "b", "c", "wide")
    r.drain(dt=15)


def test_a_job_the_box_took_back_is_requeued_not_failed_and_never_opportunistic_again(tmp_path):
    """The kernel's OOM kill reaches cloud-run as exit 137. No failure in the journal, no retry burned (the infrastructure retries stay), the lost work is counted,
    and the job waits for the normal rules: it runs again only once H has left the charge."""
    b, r = _box(tmp_path)
    r.step()
    _warm(r, 4)
    assert _opp(b) == ["c"]
    r.step(30)  # c runs for a while
    _end(b, r, "c", rc=137)
    (b.state / "finish.c").unlink()  # (the rerun waits for its own finish)
    r.step(15)
    _warm(r, 8)  # the room is still there: it must not go in opportunistically again
    assert _started(b) == ["h", "c"] and _opp(b) == ["c"] and _status(b)["opp"] == "0", b.lines()
    assert [e for e in b.events_of("done") if e[2] == "j2"] == []  # not recorded: still queued
    assert (b.run_dir() / "j2.opp1.log").exists()
    r.finish("h")
    r.step(15)  # H's charge is gone: W, the head, runs alone first (24 GB charged); C waits behind it by the normal rules
    assert _started(b) == ["h", "c", "w"] and _opp(b) == ["c"], b.lines()
    r.finish("w")
    r.step(15)
    assert _started(b) == ["h", "c", "w", "c"] and _opp(b) == ["c"], b.lines()
    r.finish("c")
    out = r.drain(dt=15)
    assert b.exit_codes() == {"j1": "0", "j2": "0", "j3": "0"}, out
    assert "needed the memory; requeued" in out and "is the box, not the job" not in out
    m = _meta(b)
    assert m["opp_kills"] == "1" and m["opp_stops"] == "0" and int(m["opp_lost_s"]) >= 2 * 30, m
    assert int(m["opp_lost_oom_s"]) == int(m["opp_lost_s"]) and m["opp_lost_gate_s"] == m["opp_lost_low_s"] == "0", m  # the kernel's kill: no stop of ours
    k = json.loads((tmp_path / "out" / "kpi.jsonl").read_text().splitlines()[-1])
    assert k["opp_kills"] == 1 and k["opp_lost_vcpu_h"] > 0 and k["failed"] == 0, k
    assert k["opp_lost_oom_vcpu_h"] == k["opp_lost_vcpu_h"] and k["opp_lost_gate_vcpu_h"] == k["opp_lost_low_vcpu_h"] == 0, k


def test_the_batch_stops_an_opportunistic_job_when_available_memory_runs_low(tmp_path):
    """Available memory under 6 % of the RAM (1.2 of 20 GB): SIGTERM to the least sunk opportunistic job before the kernel acts; it is requeued like a kernel kill."""
    b, r = _box(tmp_path)
    r.step()
    _warm(r, 4)
    assert _opp(b) == ["c"]
    b.mem_avail(0.8)
    r.step(15)  # the reading shows 0.8 GB available: the stop
    r.until(lambda: bool(r._pids("c")) and all(_dead(p) for p in r._pids("c")), "c to be stopped")
    b.mem_avail(18.0)
    r.step(15)  # the end is seen: requeued, not failed
    assert _status(b)["opp"] == "0" and _started(b) == ["h", "c"] and b.exit_codes() == {}
    r.finish("h")
    r.step(15)  # W, the head, runs alone
    r.finish("w")
    r.step(15)
    assert _started(b) == ["h", "c", "w", "c"] and _opp(b) == ["c"]  # the rerun is by the normal rules
    _end(b, r, "c")
    out = r.drain(dt=15)
    assert "box memory low" in out and "stopping j2 (opportunistic, the least sunk work" in out, out
    m = _meta(b)
    assert m["opp_stops"] == "1" and m["opp_kills"] == "1", m
    assert int(m["opp_lost_low_s"]) == int(m["opp_lost_s"]) > 0 and m["opp_lost_gate_s"] == m["opp_lost_oom_s"] == "0", m
    assert b.exit_codes() == {"j1": "0", "j2": "0", "j3": "0"}


def test_a_ramping_opportunistic_job_counts_in_the_next_ones_room(tmp_path):
    """10-20: j75 started opportunistically beside rq-p2, itself opportunistic and a few minutes old; the reading did not show rq-p2's peak yet, both grew,
    and the low-water mark stopped both. An opportunistic job under the ramp time is charged in full in the next one's room, like a guaranteed one.
    2 of 20 GB used; C = 6 GB, D = 7 GB: 2 + 7 + 2.6 (reserve) fits the 17.1 GB share alone, not with C's 6 GB still ramping."""
    b, r = _box(tmp_path, extra=[(2, 10, "d", "3.5")], ramp=300)  # (W, the wider head, keeps D a candidate)
    r.step()
    r.step(310)
    _warm(r, 2)  # H is past its ramp: C goes in on the measured room
    assert _opp(b) == ["c"], b.lines()
    r.step(25)
    r.step(25)  # past the gap, C still ramping: D does not fit
    assert _opp(b) == ["c"], b.lines()
    r.step(300)
    _warm(r, 2)  # C past its ramp: D goes in
    assert _opp(b) == ["c", "d"], b.lines()
    r.finish("h", "c", "d")
    r.drain(dt=15, finishing=True)
