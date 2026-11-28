"""The legs bench engine on the emulated G474 (crude plant: no stamped assets needed), through the daemon's HTTP door as a client uses it:
enable, a short traj run, the stat line it leaves, its replay (same command hash, similar delay), the gap table of the two, the gate that
Stops a run, and the refusals (no Enable, a traj that does not start where the legs are). Slow (the emulator at scale 0.25 is 4 wall s per
link s): marked `slow`, so the default tier skips it; run it with `-m ''` (npm test does)."""

import hashlib
import json
import os
import threading
import time
import urllib.request

import numpy as np
import pytest

from host import calib, machsel
from host import tape, tapestat
from host.legs import gap, replay
from host.legs.daemon import Daemon, open_session
from host.legs.engine import HZ, Engine

pytestmark = pytest.mark.slow
SCALE = 0.25  # link s per wall s: the emulator's plant steps at a quarter of real time (light on this laptop); delays are link time


def call(port, verb, body=None):
    data = None if verb == "status" else json.dumps(body or {}).encode()  # (status is a GET, every verb a POST)
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/{verb}", data=data)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def until(pred, what, wall=120.0):
    t0 = time.time()
    while time.time() - t0 < wall:
        got = pred()
        if got:
            return got
        time.sleep(0.2)
    raise AssertionError(f"timeout waiting for {what}: {call(PORT[0], 'status')}")


PORT = [0]


def ctl(daemon, line, wall=60.0):
    """A ctl-file command, as the shell client sends it: `<id> <line>` to cmd (renamed into place); the `result=` of its `done=<id>`."""
    cid = str(int(time.time() * 1000))
    with open(os.path.join(daemon.ctl, "cmd.tmp"), "w") as f:
        f.write(f"{cid} {line}\n")
    os.replace(os.path.join(daemon.ctl, "cmd.tmp"), os.path.join(daemon.ctl, "cmd"))

    def answered():
        try:
            kv = dict(x.split("=", 1) for x in open(os.path.join(daemon.ctl, "status.txt")).read().splitlines() if "=" in x)
        except OSError:
            return None
        return kv.get("result", "") if kv.get("done") == cid else None
    return until(answered, f"ctl {line!r}", wall)


@pytest.fixture(scope="module")
def bench(tmp_path_factory):
    d = tmp_path_factory.mktemp("legs")
    runs, ctl_dir = str(d / "runs"), str(d / "ctl")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("SP2_CALIBRATION", str(d / "calibration.json"))  # (`zero` saves the calibration: not the repo's)
        session = open_session(machsel.parse("emu"), SCALE, runs, "test")
        daemon = Daemon(Engine(session, runs, "link-test.jsonl", "emu"), ctl_dir, "127.0.0.1", 0)
        PORT[0] = daemon.port
        th = threading.Thread(target=daemon.serve, daemon=True)
        th.start()
        try:
            until(lambda: call(daemon.port, "status").get("state"), "the first status")
            yield daemon, runs
        finally:
            daemon.stop()
            th.join(30)
            session.close()


def cosine_traj(th0, amp=20.0, T=1.0, dt=0.005):
    """There and back: th0 + amp (1 - cos 2 pi t / T)/2, 63 deg/s at its fastest (a delay needs > 10), at rest at both ends."""
    t = np.arange(0.0, T + dt / 2, dt)
    return (th0[None, :] + amp * (1 - np.cos(2 * np.pi * t / T))[:, None] / 2).tolist()


def last_n(port):
    return (call(port, "status").get("run") or {}).get("n", 0)


def final_run(port, prev):
    """The report of the run after number `prev`, once it has ended and its stat is in."""
    def ended():
        r = call(port, "status").get("run") or {}
        return r if r.get("n", 0) > prev and r.get("phase") in ("done", "aborted") and (r.get("stat") is not None or not r.get("file")) else None
    return until(ended, "the run to end")


def test_refuses_to_start_before_enable(bench):
    daemon, _ = bench
    res = call(daemon.port, "start", {"mode": "arrive", "to": 40, "peak": 20})
    assert not res["ok"] and "Enable it first" in res["msg"]


def test_a_traj_run_leaves_a_stat_line_in_its_file(bench):
    daemon, runs = bench
    assert ctl(daemon, "zero all 16").startswith("zeroed")  # (the emulator's cranks land anywhere: say they stand at theta 16, as the bench's do)
    assert ctl(daemon, "enable") == "on"
    st = until(lambda: (s := call(daemon.port, "status")).get("state") == "on" and s, "state on")
    th0 = np.array(st["theta"])
    res = call(daemon.port, "start", {"mode": "traj", "traj": cosine_traj(th0), "dt": 0.005, "peak": 600})
    assert res["ok"], res
    run = final_run(daemon.port, 0)
    assert run["phase"] == "done" and run["stat"]["slow"] is False
    rec = tape.read(run["file"])
    assert rec.stat is not None and rec.end is not None and rec.end["phase"] == "done"  # the stat line is in the file, after `end`
    # (the emulated bench shows 0-3 ms on this laptop, the prototype's daemon 2.8 and 3.45 on the same paths; the real bench 12.6)
    assert 0.0 <= rec.stat["delay_ms"] < 20.0 and rec.stat["rms"] < 1.0 and rec.stat["n"] == len(rec.ticks)
    assert rec.header["machine"] == "emu" and rec.header["mode"] == "traj" and rec.header["dur"] == pytest.approx(1.0)
    # provenance: the code (git describe, -dirty when the tree is), the calibration file's bytes (zero saved it before the run), the loop rate
    assert isinstance(rec.header["git"], str) and rec.header["git"]
    assert rec.header["hz"] == HZ and rec.header["calibration_sha"] == hashlib.sha256(open(calib.default_path(), "rb").read()).hexdigest()
    assert rec.end["overruns"] >= 0 and rec.end["loop_ms_max"] >= rec.end["loop_ms_mean"] > 0 and rec.end["dropped"] == 0
    assert rec.stat == run["stat"] == tape.read(run["file"]).stat
    assert os.path.exists(os.path.join(runs, "link-test.jsonl"))  # every byte of the link is kept beside the runs


def test_the_replay_has_the_same_command_and_a_like_delay(bench, capsys):
    daemon, runs = bench
    first = sorted(f for f in os.listdir(runs) if f.startswith("run-"))[-1]
    rep = replay.replay(os.path.join(runs, first), "127.0.0.1", daemon.port, timeout=120)
    assert rep is not None and rep["phase"] == "done", rep
    a, b = tape.read(os.path.join(runs, first)), tape.read(rep["file"])
    assert a.stat is not None and b.stat is not None
    assert tapestat.recording_hash(a) == tapestat.recording_hash(b) and rep["file"] != a.path
    assert abs(a.stat["delay_ms"] - b.stat["delay_ms"]) < 2.0  # (the same emulated machine, the same path)
    assert gap.main([a.path, b.path]) == 0
    cap = capsys.readouterr()
    assert "WARNING" not in cap.err and "emu" in cap.out


def test_a_gate_stops_a_run_and_the_machine_holds(bench):
    daemon, _ = bench
    th0 = np.array(call(daemon.port, "status")["theta"])
    prev = last_n(daemon.port)
    res = call(daemon.port, "start", {"mode": "traj", "traj": cosine_traj(th0, 12.0, 0.8), "dt": 0.005, "peak": 600, "gate": 0.001})
    assert res["ok"], res
    run = final_run(daemon.port, prev)
    assert run["phase"] == "aborted" and "> 0.001" in run["why"]
    assert call(daemon.port, "status")["state"] == "stopped"  # braked and holding


def test_a_traj_must_start_where_the_legs_are(bench):
    daemon, _ = bench
    th = np.array(call(daemon.port, "status")["theta"])
    res = call(daemon.port, "start", {"mode": "traj", "traj": cosine_traj(th + 3.0), "dt": 0.005, "peak": 600})
    assert not res["ok"] and "from where the legs are" in res["msg"]
    assert not call(daemon.port, "pause")["ok"]  # (nothing is under way)
