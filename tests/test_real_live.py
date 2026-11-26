"""The real machine as a hwc session (host/reallive.py), on the emulated G474 (`emu`: a pty and a child process; no serial device is
ever opened): its hello and frames pass hwc's contract and carry the host's joints, it never parks, a page is read-only until it
claims and Stop is every page's. Loads the simulator twice (the twin, the emulator's plant): in the lane with n = 2."""

import json
import os
import time

import numpy as np
import pytest
from hwc import wire
from hwc.serve.lease import Lease

from host import machsel, reallive, robotjson
from host.policy import REAL_POLICY

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))  # link s per wall s (the emulator keeps up on a loaded computer)


@pytest.fixture(scope="module")
def session():
    out, lease = [], Lease(REAL_POLICY)
    live = reallive.build(machsel.parse("emu"), SCALE, None, out.append, lease)
    live.start()
    live.gate.watch(True)
    yield live, out, lease
    live.stop()


def _wait(out, pred, timeout=30.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        for m in list(out):
            if pred(m):
                return m
        time.sleep(0.05)
    raise AssertionError(f"nothing in {timeout:.0f} s: {[m.get('type') for m in out][-5:]}")


def test_hello_and_frame_pass_the_contract_and_carry_the_hosts_joints(session):
    live, out, _ = session
    frame = json.loads(json.dumps(_wait(out, lambda m: m.get("type") == "frame")))
    hello = json.loads(json.dumps(live.hello()))
    assert wire.check(hello, frame, robotjson.robot_of(live.rig)) == []
    assert "sim" not in hello and hello["machine"] == "emu" and [m["name"] for m in hello["modes"]] == ["idle", "script"] and list(hello["scripts"]) == ["excite"]
    j = np.asarray(frame["host"]["joints"], float)
    assert j.shape == (6, 6) and np.isfinite(j).all()
    assert np.array_equal(j.ravel(), frame["q"])  # q and host.joints: one solve
    assert len(frame["host"]["pose"]) == 6 and np.isfinite(frame["host"]["pose"]).all() and frame["driver"] is None
    assert frame["host"]["tick"]["n"] > 0 and frame["host"]["link"]["sent"] >= 0


def test_the_gate_never_parks_the_host(session):
    live, _, _ = session
    n = live.session.runner.ticks
    live.gate.watch(False)  # the last page left: a sim session parks here, the real machine's tick goes on
    assert live.gate.open
    time.sleep(1.0)
    live.gate.watch(True)
    assert live.session.runner.ticks > n and live.thread.is_alive()


def test_a_page_is_read_only_until_it_claims_and_stop_is_everyones(session):
    live, out, lease = session
    assert live.command({"type": "power", "action": "enable"}, 7) is False  # nobody claimed
    r = _wait(out, lambda m: m.get("type") == "refused" and m.get("to") == 7)
    assert r["re"] == "power" and "claim" in r["message"]
    assert live.command({"type": "mode", "mode": "idle"}, 7) is False
    assert live.command({"type": "power", "action": "stop"}, 7) is True  # Stop: every page's, no claim
    r = _wait(out, lambda m: m.get("type") == "refused" and m.get("re") == "power" and m.get("to") == 7 and "claim" not in m["message"])
    assert "stop" in r["message"]  # (the cold machine is off: the G474 refuses a stop, over the wire, said to its page)
    assert live.command({"type": "claim"}, 7) is True
    lease.take(7, {"type": "claim"})  # what the hub does with a command the session took
    assert live.command({"type": "mode", "mode": "idle"}, 7) is True and live.driver() == 7
    lease.leave(7)


def test_a_real_frame_says_what_the_simulated_one_says(rig_json, session):
    """One vocabulary: every key of the real hello and frame is the simulated session's own (the real-only ones listed), and the keys a
    running mode adds are the ones host/hostframe.py MODE_KEYS lets the real frame say none of (no second truth)."""
    from host import hostframe, report
    from host.live import Live
    sim = Live(rig_json, lambda m: None, powered=True, seed=5)
    sim.runner.advance(0.2)
    sf, sh = report.frame(sim), report.hello(sim)
    live, out, _ = session
    rf, rh = _wait(out, lambda m: m.get("type") == "frame"), live.hello()
    assert set(rf) - set(sf) == {"driver"} and set(sf) - set(rf) == {"sim"}
    assert set(sf["host"]) <= set(rf["host"]) and set(rf["host"]) - set(sf["host"]) == {"joints", "link", "tick", "failed"}  # idle sim: the real frame says all of it
    assert set(rh) - set(sh) == {"machine"} and set(sh) - set(rh) == {"ret", "rally", "sim"} and hostframe.MODE_KEYS <= set(sf["host"])
    assert set(rh["balance"]) == set(sh["balance"]) and rh["ratio"] == sh["ratio"] and rh["home"] == sh["home"]


def test_a_machine_that_gives_no_status_is_not_served(monkeypatch):
    monkeypatch.setattr(reallive, "SETTLE", 0.0)
    with pytest.raises(Exception, match="gave no status"):
        reallive.build(machsel.parse("emu"), SCALE, None, lambda m: None, Lease(REAL_POLICY))
