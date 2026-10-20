"""The preemptible tier (tools/cloud-batch-opp.sh). A job is charged its peak memory for its whole run, but a heavy one spends most of it far below (rq-b2: charged 51.6 of
54.7 GB, at 2 GB and 1.2 cores for tens of minutes) and the box idled behind the charge. A job the normal rules refuse for the CHARGED memory starts opportunistically when the
box MEASURES room (CPU on the 60 s mean as for an over-the-slots start, and used memory + the job's charge + a reserve within the lane's share); it is outside the books of the
guaranteed jobs, the kernel's first victim, and a job the box took back is requeued, not failed. 8 vCPU / 20 GB box: 10 slots, cap 20 charged, lane share 17.1 GB.
H (n=2, 8 GB a process = 16 GB charged) holds the charge; C (n=2, 3 GB = 6 GB) does not fit beside it by charge, though the box is nearly empty. W (n=C+1, 24 GB
charged: it runs only alone) is the starved head: the widest job that has not fit for 2+ ticks is never opportunistic, so C is only a candidate because W is wider."""

import json
import shutil
import subprocess
import time

from batch_driver import ROOT, Batch, Run, _dead
from test_cloud_batch_cpu import _status, _warm


def _box(tmp_path, avail=18.0, cores=1.0, c_n=2, c_mem="3", env=None, extra=(), head=True):
    b = Batch(tmp_path)
    (b.tmp / "state" / "mem").write_text("20\n")
    b.cpu(cores)
    b.mem_avail(avail)
    b.env["SP2_BATCH_OPP_RAMP_S"] = "0"  # (the ramp guard has its own test; the others start the opportunistic job beside a job that has long peaked)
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
    assert _started(b) == ["h"] and _opp(b) == []  # H fits; C: 16 + 6 GB charged > 17.1 and no reading yet
    _warm(r, 3)  # t = 45 s: the readings are there, H started 45 s ago
    assert _started(b) == ["h"]
    r.step(15)  # t = 60 s: ~1 of 8 cores busy, 2 of 20 GB used: 2 + 6 + 2.6 (the reserve) <= 17.1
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
        "cpu": dict(cores=7.5),  # 7.5 busy + 1.7 expected > 8 cores
        "cap": dict(c_n=20, c_mem="0.1"),  # 2 + 20 > the cap of 20 charged (2 GB charged: it is the cap, not the memory, that says no)
    }
    for name, kw in cases.items():
        sub = tmp_path / name
        sub.mkdir()
        b, r = _box(sub, **kw)
        r.step()
        if name == "stale":
            _warm(r, 2)
            (b.state / "cpu.off").write_text("")  # the readings stop at t = 30 s
            r.step(35)  # t = 65: the newest is 35 s old
            _warm(r, 4)
        else:
            _warm(r, 8)
        assert _started(b) == ["h"] and _opp(b) == [], (name, b.lines())
        r.finish("h")
        r.drain(dt=15, finishing=True)


def test_a_test_gate_on_its_way_stops_it_and_the_gate_going_lets_it_in(tmp_path):
    b, r = _box(tmp_path, env={"SP2_GATE_HOLD_S": "30"})
    sleeper = subprocess.Popen(["sleep", "600"])
    try:
        (tmp_path / "state" / f"gate.{sleeper.pid}").write_text("1000000\n")
        r.step()
        r.step(31)
        r.step(15)  # past the hold: H starts (by slots and charge), C does not (the gate is still about)
        _warm(r, 8)
        assert _started(b) == ["h"] and _opp(b) == []
        sleeper.kill()
        sleeper.wait()
        r.step(15)  # the gate is gone, 60 s since H started, the readings are fresh: C goes in at once
        assert _started(b) == ["h", "c"] and _opp(b) == ["c"]
        r.finish("h", "c")
        r.drain(dt=15, finishing=True)
    finally:
        sleeper.kill()


def test_no_start_inside_the_gap_after_the_last_start(tmp_path):
    b, r = _box(tmp_path, extra=[(2, 10, "d", "3")])
    r.step()
    _warm(r, 4)  # t = 60: C is let in (est 20 min before D's 10)
    assert _opp(b) == ["c"]
    r.step(15)
    r.step(15)  # t = 90: D would fit the room, but C is only 30 s old
    assert _opp(b) == ["c"]
    r.step(30)  # t = 120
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
    b.add("x", 8, 20, "wide", "out", "--mem", "0.1")  # the slots are full but the charge fits: an over-the-slots start, not an opportunistic one
    r = Run(b)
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
    k = json.loads((tmp_path / "out" / "kpi.jsonl").read_text().splitlines()[-1])
    assert k["opp_kills"] == 1 and k["opp_lost_vcpu_h"] > 0 and k["failed"] == 0, k


def test_the_batch_stops_the_newest_opportunistic_job_when_available_memory_runs_low(tmp_path):
    """Available memory under 6 % of the RAM (1.2 of 20 GB): SIGTERM to the newest opportunistic job before the kernel acts; it is requeued like a kernel kill."""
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
    assert "box memory low" in out and "stopping j2 (opportunistic, the newest)" in out, out
    m = _meta(b)
    assert m["opp_stops"] == "1" and m["opp_kills"] == "1", m
    assert b.exit_codes() == {"j1": "0", "j2": "0", "j3": "0"}


def test_the_starved_head_is_never_opportunistic_however_much_room_there_is(tmp_path):
    """C alone in the queue is the head after 2 ticks (the widest job that has not fit): the biggest charge, the likeliest kill. It waits for the normal rules."""
    b, r = _box(tmp_path, head=False)
    r.step()
    _warm(r, 12)  # three minutes of room
    assert _started(b) == ["h"] and _opp(b) == [], b.lines()
    r.finish("h")
    r.step(15)
    assert _started(b) == ["h", "c"] and _opp(b) == []  # by the normal rules, once H's charge is gone
    r.finish("c")
    r.drain(dt=15)


def test_a_held_test_gate_stops_the_newest_opportunistic_job(tmp_path):
    """The gate's timing tests want a quiet box: SIGTERM to the newest opportunistic job (as the low-water stop), requeued, no new one while the gate is held."""
    b, r = _box(tmp_path)
    sleeper = subprocess.Popen(["sleep", "600"])
    try:
        r.step()
        _warm(r, 4)
        assert _opp(b) == ["c"]
        (tmp_path / "state" / f"gate.{sleeper.pid}").write_text(f"{r.t}\n")
        r.step(15)  # the gate is on its way: nothing starts, the opportunistic job is stopped
        r.until(lambda: bool(r._pids("c")) and all(_dead(p) for p in r._pids("c")), "c to be stopped")
        r.step(15)
        assert _status(b)["opp"] == "0" and _status(b)["gates"] == "1" and b.exit_codes() == {}
        _warm(r, 4)
        assert _started(b) == ["h", "c"] and _opp(b) == ["c"]
        sleeper.kill()
        sleeper.wait()
        r.finish("h")
        r.step(15)  # the gate is gone; W, the head, runs alone
        r.finish("w")
        r.step(15)  # C, taken back, runs by the normal rules
        _end(b, r, "c")
        out = r.drain(dt=15)
        assert "a test gate is held: stopping j2 (opportunistic, the newest)" in out, out
        assert _meta(b)["opp_stops"] == "1" and _meta(b)["opp_kills"] == "1" and set(b.exit_codes()) == {"j1", "j2", "j3"}
    finally:
        sleeper.kill()


def test_a_job_the_box_took_back_stays_non_opportunistic_across_a_runner_restart(tmp_path):
    """The kill is a journal event (`noopp <id>`): a restarted runner reads it back and does not start the job opportunistically again. An old journal has none."""
    b, r = _box(tmp_path)
    r.step()
    _warm(r, 4)
    assert _opp(b) == ["c"]
    _end(b, r, "c", rc=137)
    r.step(15)
    assert [e[1:] for e in b.events_of("noopp")] == [["noopp", "j2"]]
    r.terminate()  # the runner goes (running jobs are killed and stay queued)
    time.sleep(1.1)  # (a batch dir is named by the second)
    shutil.rmtree(tmp_path / "ticks")  # (the driver of the first run)
    (b.state / "cpu.acc").unlink()
    (b.state / "finish.c").unlink()
    r2 = Run(b)
    r2.step()
    _warm(r2, 8)  # the room is there again; the journal says this job was taken back
    assert _started(b) == ["h"] and len(_opp(b)) == 1, (b.starts(), b.lines())
    r2.terminate()


def test_the_backfill_test_counts_the_guaranteed_jobs_only():
    """head_waits: would starting <i> take slots or memory the starved head needs? Opportunistic slots are outside both books (busy - oppn), as in slot_ok."""
    lib = ROOT / "tools" / "cloud-batch-lib.sh"
    script = f"""
. {lib}
declare -a J_n=(2 3) J_mb=(1000 1000)
SLOTS=10 MEMBUDGET=0 memuse=0
busy=6 oppn=4; head_waits 0 1 && echo blocks || echo clear      # 2 guaranteed + 2 + 3 = 7 <= 10 (6 + 2 + 3 = 11 had the opportunistic 4 counted)
busy=6 oppn=0; head_waits 0 1 && echo blocks || echo clear      # 6 + 2 + 3 = 11 > 10
MEMBUDGET=6000 memuse=2000 busy=6 oppn=4; head_waits 0 1 && echo blocks || echo clear   # slots clear; memory 2000 + 2000 + 3000 = 7000 > 6000
"""
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30).stdout.split()
    assert out == ["clear", "blocks", "blocks"], out


def test_a_guaranteed_job_still_ramping_counts_at_its_full_charge_in_the_memory_test(tmp_path):
    """r5: rq-p2 started on 7.7 GB used beside two guaranteed jobs a minute old, whose peaks were still to come, and the box ran out. H's charge (16 GB) is added to the
    reading for SP2_BATCH_OPP_RAMP_S (300) s after H starts: 2 + 16 + 6 + 2.6 GB > 17.1, so C waits; at 300 s the reading is all there is and C goes in."""
    b, r = _box(tmp_path, env={"SP2_BATCH_OPP_RAMP_S": "300"})
    r.step()
    _warm(r, 15)  # t = 225 s: the CPU room and the gap are long there, H is 225 s old
    assert _started(b) == ["h"] and _opp(b) == [], b.lines()
    _warm(r, 5)  # t = 300 s
    assert _started(b) == ["h", "c"] and _opp(b) == ["c"], b.lines()
    r.finish("h", "c")
    r.drain(dt=15, finishing=True)
