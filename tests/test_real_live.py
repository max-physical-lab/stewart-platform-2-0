"""The real machine as a hwc session (host/served/reallive.py), on the emulated G474 (`emu`: a pty and a child process; no serial device is
ever opened): its hello and frames pass hwc's contract and carry the host's joints, it never parks, the lease is host/leasing.py's
(the first command of a free lease takes it) and Stop is every page's. Loads the simulator twice (the twin, the emulator's plant): in the lane with n = 2."""

import json
import os
import time

import numpy as np
import pytest
from hwc import wire
from hwc.serve.lease import Lease

from host import leasing, machsel, modereg, robotjson
from host.served import reallive, realscripts
from host.safety import modegate
from host.opening import Opening
from host.policy import REAL_POLICY

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))  # link s per wall s (the emulator keeps up on a loaded computer)


@pytest.fixture(scope="module")
def session():
    out, lease = [], Lease(REAL_POLICY)
    live = reallive.build(machsel.parse("emu"), Opening(SCALE), out.append, lease)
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
    assert "sim" not in hello and hello["machine"] == "emu" and [m["name"] for m in hello["modes"]] == list(modereg.MODES) and list(hello["scripts"]) == list(realscripts.REGISTRY)
    assert {n for n, m in hello["readiness"]["modes"].items() if m["ok"]} == set(modegate.RUNS) and frame["mode"] == "idle"
    q = np.asarray(frame["q"], float)  # the joint vector the pages draw: 6 legs × 6, solved on the host at base.pose
    assert q.shape == (36,) and np.isfinite(q).all() and "joints" not in frame["host"] and "drawn" not in frame["host"]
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


def test_first_command_takes_a_free_lease_and_another_page_is_refused(session):
    live, out, lease = session
    assert live.command({"type": "power", "action": "enable"}, 7) is True  # nobody holds the lease: taken (host/leasing.py rule 1)
    lease.take(7, {"type": "power", "action": "enable"})  # what the hub does with a command the session took
    assert live.command({"type": "mode", "mode": "idle"}, 8) is False
    r = _wait(out, lambda m: m.get("type") == "refused" and m.get("to") == 8)
    assert r["re"] == "mode" and "page #7" in r["message"]
    assert live.command({"type": "power", "action": "stop"}, 8) is True and live.command({"type": "stopScript"}, 8) is True
    assert leasing.driver(live) == 7 and live.command({"type": "claim"}, 7) is True  # a claim is taken (bool: the hub's contract; admit says "claimed")
    lease.leave(7)


def test_stopscript_free_on_real(session):
    live, out, lease = session
    lease.take(7, {"type": "claim"})
    assert live.command({"type": "stopScript"}, 8) is True  # a script's Stop: every page's (12 §3.3)
    assert live.command({"type": "script", "name": "excite"}, 8) is False
    lease.leave(7)


def test_force_needs_hand_on_plate(session):
    live, out, lease = session
    lease.take(7, {"type": "claim"})
    assert live.command({"type": "power", "action": "release", "force": True}, 7) is False
    assert _wait(out, lambda m: m.get("to") == 7 and m.get("code") == "needs_force_confirm")
    assert live.command({"type": "power", "action": "release", "force": True, "hand_on_plate": True}, 7) is False  # an agent's
    assert _wait(out, lambda m: m.get("to") == 7 and m.get("code") == "force_human_only")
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
    rf, rh = _wait(out, lambda m: m.get("type") == "frame" and "sim" in m), live.hello()  # (once the emulator has reported its world)
    assert set(rf) == set(sf)  # driver, lease, power_can on both (P1.3, P1.5); an emulator's world as the SIM's `sim` (host/emuworld.py)
    assert set(sf["sim"]) == set(rf["sim"])  # (the emulator's pace as the SIM's: host/emulator.py Emulator.pace)
    assert rf["sim"]["rtMax"] > 0 and rf["rt"] > 0 and isinstance(rf["sim"]["behind"], bool), (rf["rt"], rf["sim"])
    assert set(sf["host"]) <= set(rf["host"]) and set(rf["host"]) - set(sf["host"]) == {"link", "tick", "failed", "late_frames"}  # idle sim: the real frame says all of it
    assert set(rh) ^ set(sh) == {"sim"} and hostframe.MODE_KEYS <= set(sf["host"])
    assert set(rh["balance"]) == set(sh["balance"]) and rh["ratio"] == sh["ratio"] and rh["home"] == sh["home"]
