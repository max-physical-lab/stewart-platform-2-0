"""The preemptible tier, second half (tests/test_cloud_batch_opp.py has the first): a starved head is never opportunistic, a live test gate stops the newest opportunistic job,
a kill outlives a runner restart (journal event noopp), and the backfill test counts the guaranteed jobs only."""

import shutil
import subprocess
import time

from batch_driver import ROOT, Run, _dead
from test_cloud_batch_cpu import _status, _warm
from test_cloud_batch_opp import _box, _end, _meta, _opp, _started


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
        assert "a test gate is live: stopping j2 (opportunistic, the newest)" in out, out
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
    for _ in range(50):  # (a loaded box can reap the stub's exit a tick later: tick on, the fake clock stays)
        if b.events_of("noopp"):
            break
        r.step()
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
CAP=10 MEMBUDGET=0 memuse=0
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
