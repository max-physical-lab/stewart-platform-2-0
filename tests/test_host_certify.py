"""A way out certified off the session thread (host/certify.py, the live server's Live(background=True)):
the host goes on ticking while it is walked, commands needing the motion space wait for it in
order, Stop acts at once and cancels it, and a machine that changed meanwhile refuses it."""

import threading
import time

import numpy as np

from host.live import Live

YAW = [0, 0, 0, 0, 0, 38.75]  # released there, it collapses onto its parts (tests/test_host_release.py)


def _run(s: Live, seconds: float) -> dict:
    s.runner.advance(s.plant.t + seconds)
    s._commands()  # as the session loop does before each chunk: a way out that is in is committed
    s._power()
    return s._frame()


def _streamed(s: Live, timeout: float = 60.0) -> None:
    """Until the wall's child (host/wallgate.py) has answered the stream and the session handed it
    on: the live loop polls it every chunk in wall time; driven by hand, simulated time does not wait."""
    t0, target = time.time(), s.motion.target().copy()
    while np.array_equal(s.motion.target(), target):
        assert time.time() - t0 < timeout, "the wall never answered"
        time.sleep(0.02)
        s._commands()


def _collapsed(rig_json, out: list) -> tuple[Live, threading.Event]:
    """Enabled where it fell onto its parts; the next way out waits for the returned gate."""
    s = Live(rig_json, out.append, powered=True, seed=0, background=True)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": YAW, "speed": 0.5})  # from inside the space: certified at once
    _run(s, 1.5)
    s._apply({"type": "power", "action": "release"})
    _run(s, 2.5)
    s._apply({"type": "power", "action": "enable"})
    _run(s, 0.3)
    s._apply({"type": "mode", "mode": "move"})
    gate, move = threading.Event(), s.safety.move

    def gated(start, target, cancelled=lambda: False):
        gate.wait(60)
        return move(start, target, cancelled)
    s.safety.move = gated
    out.clear()
    return s, gate


def test_the_host_ticks_while_a_way_out_is_certified_then_the_move_runs_home(rig_json):
    s, gate = _collapsed(rig_json, out := [])
    rest, t0 = s.host.setpoint.copy(), s.plant.t
    s.command({"type": "move", "target": s.plant.home.tolist(), "speed": 1}, page=4)
    f = _run(s, 0.2)
    assert s.certifier.busy and f["host"]["certifying"] == {"move": s.plant.home.tolist()}
    assert s.plant.t > t0 + 0.19 and f["host"]["t"] > t0 + 0.19  # simulated, and the host ticked
    assert np.array_equal(s.host.setpoint, rest) and f["host"]["mode"] == "move" and f["host"]["move"] is None
    gate.set()
    s.certifier.wait(s)  # the walk's seconds
    planned = [m for m in out if m["type"] == "planned"]
    assert planned and planned[0]["to"] == 4 and s.target_by == 4
    f = _run(s, planned[0]["T"] + 0.3)
    assert f["host"]["certifying"] is None
    assert np.abs(np.array(f["sim"]["world"]) - s.plant.home).max() < 0.05


def test_stop_acts_at_once_and_cancels_the_way_out(rig_json):
    s, gate = _collapsed(rig_json, out := [])
    s.command({"type": "move", "target": s.plant.home.tolist(), "speed": 1}, page=4)
    _run(s, 0.05)
    s.command({"type": "power", "action": "stop"}, page=4)
    _run(s, 0.05)
    assert s.runner.machine.status().state == "stopped"  # not behind the way out
    gate.set()
    s.certifier.wait(s)
    refused = [m for m in out if m["type"] == "refused"]
    assert refused and refused[0]["re"] == "move" and "cancelled" in refused[0]["message"]
    assert s.motion.plan is None and not s.certifier.busy


def test_commands_needing_the_space_wait_in_order_and_a_new_mode_cancels(rig_json):
    s, gate = _collapsed(rig_json, out := [])
    s.command({"type": "move", "target": s.plant.home.tolist(), "speed": 1}, page=4)
    _run(s, 0.05)
    s.command({"type": "mode", "mode": "stream"}, page=5)  # cancels the Go; waits for the walker
    s.command({"type": "stream", "pose": (s.plant.home + [4, 0, 0, 0, 0, 0]).tolist()}, page=5)
    _run(s, 0.05)
    assert [m["type"] for _, m in s.later] == ["mode", "stream"] and s.mode == "move"
    gate.set()
    s.certifier.wait(s)  # the Go: cancelled
    _run(s, 0.0)  # the waiting mode: Stream from outside the space, its way in certified (again off the thread)
    s.certifier.wait(s)
    _run(s, 0.0)  # and the target that waited for it, held until the way in is in
    assert [m["message"][:9] for m in out if m["type"] == "refused"] == ["cancelled"]
    assert s.mode == "stream" and s.entering is not None and np.allclose(s.held, s.plant.home + [4, 0, 0, 0, 0, 0])
    _run(s, 3.0)  # home (the hand-over to the stream at the chunk's end: _power)
    _streamed(s)
    f = _run(s, 1.5)
    assert np.abs(np.array(f["sim"]["world"]) - (s.plant.home + [4, 0, 0, 0, 0, 0])).max() < 0.1


def test_a_machine_that_changed_meanwhile_refuses_the_way_out(rig_json):
    s, gate = _collapsed(rig_json, out := [])
    s.command({"type": "move", "target": s.plant.home.tolist(), "speed": 1}, page=4)
    _run(s, 0.05)
    s.host.setpoint = s.host.setpoint + [0, 0, 0.1, 0, 0, 0]  # as if something else had moved it
    gate.set()
    s.certifier.wait(s)
    refused = [m for m in out if m["type"] == "refused"]
    assert refused and "changed while the way out was certified (moved)" in refused[0]["message"]
    assert s.motion.plan is None


def test_inside_the_space_go_is_certified_at_once_in_the_background_too(rig_json):
    s = Live(rig_json, (out := []).append, powered=True, seed=0, background=True)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": s.plant.home.tolist(), "speed": 1}, page=2)
    assert not s.certifier.busy and [m["to"] for m in out if m["type"] == "planned"] == [2]
