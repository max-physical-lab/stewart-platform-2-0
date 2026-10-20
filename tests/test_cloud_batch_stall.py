"""The stall watch (tools/cloud-batch-stall.sh). A quiet log is not a dead job: j22 (`npm run assets`, n=24) was killed "stalled" after 2016 s while its space search printed nothing for
1200 s on a box at load 54 on 32 cores, alive and burning CPU. A job is stalled only when its log has been silent for SP2_BATCH_STALL_S AND the CPU of its unit on the box (read by the 10 s probe)
grew by under ~1 CPU-second a minute over that window; without a CPU reading the log rule applies, scaled by max(1, load/vCPU). Also: the thrash guard is 1.5 x vCPU, the probe's ssh tolerates a loaded
box, and the KPI counts the kills and the saves. 8 vCPU stub box; the fake clock moves 15 s a tick; STALL_S = 120."""

import json
import os
import subprocess

from batch_driver import ROOT, T0, Batch, Run
from lane_remote_box import Box
from test_cloud_batch_opp import _box, _meta, _opp, _warm

STALL = "120"


def _job(tmp_path, load=None, **env):
    b = Batch(tmp_path)
    (b.tmp / "state" / "mem").write_text("20\n")
    b.cpu(2)
    b.mem_avail(10)  # (the readings carry the load only beside the memory fields)
    if load is not None:
        b.load(load)
    b.add("x", 2, 60, "w")  # prints one line, then nothing
    r = Run(b, env={"SP2_BATCH_STALL_S": STALL, **env})
    r.step()
    return b, r, r._pids("w")[0]


def _burn(r, b, pid, rate, dt=15):
    """One tick, dt later, with the job's unit having used `rate` cores since the start."""
    b.jcpu((pid, rate * (r.t + dt - T0)))
    r.step(dt)


def test_a_silent_job_that_still_burns_cpu_is_alive_and_one_whose_cpu_stops_is_killed_after_its_window(tmp_path):
    b, r, pid = _job(tmp_path)
    for _ in range(13):  # 195 s of silence at 4 cores: past the 120 s limit, not stalled
        _burn(r, b, pid, 4)
    assert r.alive() and not b.events_of("done") and r.t - T0 == 195
    burnt = 4 * 195
    b.jcpu((pid, burnt))  # the unit stops using CPU (the same reading from now on)
    for _ in range(7):  # 105 s on: the window still holds the burning part
        r.step(15)
    assert not b.events_of("done"), "killed while its window still shows the CPU"
    out = r.drain(dt=15)
    assert [d[10] for d in b.done()] == ["stalled"] and b.done()[0][8] == "124"
    assert 195 + 105 <= r.t - T0 <= 195 + 135 + 30  # about one window after the CPU stopped
    assert out.count("alive but silent") == 1 and "grew 0.0 CPU-s in the window" in out and "killing (stalled)" in out, out
    assert (_meta(b)["stall_kills"], _meta(b)["stall_saves"]) == ("1", "1")
    k = json.loads((b.tmp / "out" / "kpi.jsonl").read_text().splitlines()[-1])
    assert (k["stall_kills"], k["stall_saves"]) == (1, 1)


def test_log_output_clears_the_silence_so_a_second_silence_is_a_second_save(tmp_path):
    b, r, pid = _job(tmp_path)
    for _ in range(9):
        _burn(r, b, pid, 4)  # 135 s: saved once
    with (b.run_dir() / "j1.log").open("a") as f:
        f.write("a line\n")  # the log grows: the silence starts over
    _burn(r, b, pid, 4)
    for _ in range(9):
        _burn(r, b, pid, 4)
    r.terminate()
    assert _meta(b)["stall_saves"] == "2"


def test_without_a_cpu_reading_the_log_rule_is_scaled_by_the_load(tmp_path):
    for load, killed_at in ((13.5, 225), (2.0, 135)):  # 13.5 on 8 vCPU = 1.69: 120 s -> 202 s of silence (the log was last seen growing at t = 15); load under the vCPUs: 120 s
        sub = tmp_path / f"load{load}"
        sub.mkdir()
        b, r, _ = _job(sub, load=load)
        while r.step(15):
            pass
        assert r.t - T0 == killed_at, (load, r.t - T0)
        assert [d[10] for d in b.done()] == ["stalled"]
        assert (_meta(b)["stall_kills"], _meta(b)["stall_saves"]) == ("1", "0")


def test_a_probe_that_stopped_answering_leaves_the_plain_log_rule(tmp_path):
    b, r, pid = _job(tmp_path, load=13.5)
    _burn(r, b, pid, 4)
    (b.state / "cpu.off").write_text("")  # no more readings: no CPU, and no load to scale by
    while r.step(15):
        pass
    assert r.t - T0 == 120 + 15 and [d[10] for d in b.done()] == ["stalled"]  # (the first reading is stale after 30 s: the scale is gone)


def test_the_thrash_guard_is_one_and_a_half_times_the_vcpus(tmp_path):
    for name, load, opp in (("under", 11, ["c"]), ("over", 13, [])):  # 8 vCPU: 12 is the limit (it was 16)
        sub = tmp_path / name
        sub.mkdir()
        b, r = _box(sub, load=load)
        r.step()
        _warm(r, 8)
        assert _opp(b) == opp, (name, b.lines())
        r.drain(dt=15, finishing=True)


def test_the_load_limit_has_a_knob(tmp_path):
    b, r = _box(tmp_path, load=13, env={"SP2_BATCH_LOAD_MAX_PCT": "200"})
    r.step()
    _warm(r, 8)
    assert _opp(b) == ["c"]
    r.drain(dt=15, finishing=True)


# --- the probe: the remote script and the ssh it goes through -------------------------------------------------------------------------------

REC = '#!/bin/bash\necho "$@" >> "$REC_DIR/ssh.args"\ncat > "$REC_DIR/ssh.stdin"\n'


def test_the_probe_reads_the_job_units_over_a_patient_ssh_and_the_default_ssh_is_patient_too(tmp_path):
    box = Box(tmp_path)
    (tmp_path / "bin" / "ssh").write_text(REC)
    env = box.env | {"REC_DIR": str(tmp_path)}
    r = subprocess.run(["bash", str(ROOT / "tools" / "cloud-cpu.sh")], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    args = (tmp_path / "ssh.args").read_text()
    assert "ConnectTimeout=15" in args and "ServerAliveInterval=10" in args and "ServerAliveCountMax=3" in args and "sh -s" in args, args
    script = tmp_path / "ssh.stdin"
    assert "usage_usec" in script.read_text()
    cg = tmp_path / "cg" / "system.slice"
    for unit, usec in (("lane-work-abc1234-4242", 7_500_000), ("lane-def5678-99", 1_000_000)):
        (cg / f"sp2-job-{unit}.service").mkdir(parents=True)
        (cg / f"sp2-job-{unit}.service" / "cpu.stat").write_text(f"usage_usec {usec}\nuser_usec 1\nsystem_usec 2\n")
    (cg / "other.service").mkdir()
    (cg / "other.service" / "cpu.stat").write_text("usage_usec 5\n")  # not a job unit
    out = subprocess.run(["sh", str(script)], env={**os.environ, "CG": str(tmp_path / "cg")}, capture_output=True, text=True, timeout=30).stdout
    assert sorted(ln for ln in out.splitlines() if ln.startswith("J ")) == ["J lane-def5678-99 1000000", "J lane-work-abc1234-4242 7500000"]
    (tmp_path / "ssh.args").unlink()
    r = subprocess.run(["bash", "-c", f". {ROOT}/tools/cloud-lib.sh; ssh_ ubuntu@192.0.2.1 true"], env=env, capture_output=True, text=True, timeout=30)
    args = (tmp_path / "ssh.args").read_text()
    assert "ConnectTimeout=20" in args and "ServerAliveInterval=15" in args and "ServerAliveCountMax=8" in args, (args, r.stderr)
