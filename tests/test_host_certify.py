"""A way out certified in the worker process (host/safety/certify.py, host/worker.py, the live server's
Live(background=True)): the host goes on ticking while it is walked, commands needing the motion
space wait for it in order, Stop acts at once and cancels it, and a machine that changed meanwhile
refuses it. The worker is the process's, shared by these sessions; its gate holds each walk."""

import time

import numpy as np
import pytest

from host.live import Live
from tests import session
from tests.session import drive
from tests.built import SAG_TOL, held


def _streamed(s: Live, pose, timeout: float = 60.0) -> None:
    """Until the wall's child (host/safety/wallgate.py) has answered the stream and the session handed `pose` on:
    the live loop polls it every chunk in wall time; driven by hand, simulated time does not wait. Waits
    for the pose itself, not for a change: the answer may already be in by the time the caller looks."""
    t0 = time.time()
    while not np.allclose(s.motion.target(), pose):
        assert time.time() - t0 < timeout, "the wall never answered"
        time.sleep(0.02)
        s._commands()


@pytest.fixture
def fallen(rig_json, collapse_file, stopping):
    """(make(out) -> (session, gate)): enabled where it fell onto its parts (tests/conftest.py), in Move, its
    worker built; ways out wait for the gate."""
    made = []

    def make(out):
        s = stopping(session.restored(rig_json, collapse_file, out, background=True))
        s._apply({"type": "mode", "mode": "move"})
        gate, t0 = s.certifier.worker.gate, time.time()
        while not s.certifier.worker.ready:  # built (else its stage is "building", not "paused")
            assert time.time() - t0 < 120, "the worker never built"
            time.sleep(0.05)
        gate.clear()
        out.clear()
        made.append(gate)
        return s, gate
    yield make
    for gate in made:  # the worker is shared: open for whatever comes next
        gate.set()


def test_the_host_ticks_while_a_way_out_is_certified_then_the_move_runs_home(fallen):
    s, gate = fallen(out := [])
    rest, t0 = s.host.setpoint.copy(), s.plant.t
    s.command({"type": "move", "target": s.plant.home.tolist(), "speed": 1}, page=4)
    f = drive(s, 0.2)
    assert s.certifier.busy and f["host"]["certifying"] == {"move": s.plant.home.tolist(), "mode": "move", "stage": "paused"}  # not started
    assert s.plant.t > t0 + 0.19 and f["host"]["t"] > t0 + 0.19  # simulated, and the host ticked
    assert np.array_equal(s.host.setpoint, rest) and f["host"]["mode"] == "move" and f["host"]["move"] is None
    gate.set()
    stages = set()
    while s.certifier.busy:  # the walk's seconds, its progress in the frames
        stages.add((drive(s, 0.05)["host"]["certifying"] or {}).get("stage"))
    # its stages (host/safety/guard.py, host/safety/escape.py): which a frame catches is the walk's timing (the straight line, tried first, is refused
    # within a sample or two from this collapse on the built geometry); the frames carry the way out's progress
    shown = stages - {None}
    assert shown and shown <= {"the straight line", "down what it rests on", "toward the space"} | {
        x for x in shown if x.startswith("in the space, to the target")}, stages
    planned = [m for m in out if m["type"] == "planned"]
    assert planned and planned[0]["to"] == 4 and s.target_by == 4
    f = drive(s, planned[0]["T"] + 0.3)
    assert f["host"]["certifying"] is None
    assert np.abs(np.array(f["base"]["pose"]) - held(s.plant.home)).max() < SAG_TOL  # home, less gravity's sag


def test_stop_acts_at_once_and_cancels_the_way_out(fallen):
    s, gate = fallen(out := [])
    s.command({"type": "move", "target": s.plant.home.tolist(), "speed": 1}, page=4)
    drive(s, 0.05)
    s.command({"type": "power", "action": "stop"}, page=4)
    drive(s, 0.05)
    assert s.runner.machine.status().state == "stopped"  # not behind the way out
    gate.set()
    s.certifier.wait(s)
    refused = [m for m in out if m["type"] == "refused"]
    assert refused and refused[0]["re"] == "move" and "cancelled" in refused[0]["message"]
    assert s.motion.plan is None and not s.certifier.busy


def test_a_new_mode_drops_the_way_out_at_once_and_runs_in_the_same_pass(fallen):
    """The Go's walk is left to stop at its next sample (held here at the gate): the job is
    dropped now, refused to every page, and the mode runs behind it; it no longer sat "busy" at
    the cancelled walk's frozen percent while the page fell back to Move (both modes at 8 %)."""
    s, gate = fallen(out := [])
    s.command({"type": "move", "target": s.plant.home.tolist(), "speed": 1}, page=4)
    f = drive(s, 0.05)
    assert f["host"]["certifying"]["mode"] == "move"  # a Go's says its mode (the page shows Move, not the old one)
    s.command({"type": "mode", "mode": "stream"}, page=5)
    s.command({"type": "stream", "target": (s.plant.home + [4, 0, 0, 0, 0, 0]).tolist()}, page=5)
    s._commands()
    refused = [m for m in out if m["type"] == "refused"]
    assert [(m["re"], m["message"], "to" in m) for m in refused] == [("move", "cancelled: mode stream", False)]
    assert s.certifier.job.about == {"mode": "stream"} and [m["type"] for _, m in s.later] == ["stream"]
    f = drive(s, 0.0)
    assert f["host"]["certifying"]["mode"] == "stream"
    gate.set()  # the old walk stops at its next sample, the way in walks after it
    s.certifier.wait(s)
    f = drive(s, 0.0)  # the target that waited for it, held until the way in is in
    assert s.mode == "stream" and s.entering is not None and np.allclose(s.held, s.plant.home + [4, 0, 0, 0, 0, 0])
    assert f["host"]["target"] == s.held.tolist() and f["host"]["targetBy"] == 5  # where it will drive
    drive(s, 3.0)  # into the space (the hand-over to the stream at the chunk's end: _power)
    _streamed(s, s.plant.home + [4, 0, 0, 0, 0, 0])
    f = drive(s, 3.0)
    assert np.abs(np.array(f["base"]["pose"]) - (s.plant.home + [4, 0, 0, 0, 0, 0])).max() < 0.1


def test_the_same_mode_again_does_not_cancel_its_way_in(fallen):
    s, gate = fallen(out := [])
    s.command({"type": "mode", "mode": "stream"}, page=5)
    s._commands()
    job = s.certifier.job
    s.command({"type": "mode", "mode": "stream"}, page=6)  # another page, the same mode
    s._commands()
    assert s.certifier.job is job and not [m for m in out if m["type"] == "refused"]
    gate.set()
    s.certifier.wait(s)
    s._commands()
    assert s.mode == "stream" and s.entering is not None and not [m for m in out if m["type"] == "refused"]


def test_a_machine_that_changed_meanwhile_refuses_the_way_out(fallen):
    s, gate = fallen(out := [])
    s.command({"type": "move", "target": s.plant.home.tolist(), "speed": 1}, page=4)
    drive(s, 0.05)
    s.host.setpoint = s.host.setpoint + [0, 0, 0.1, 0, 0, 0]  # as if something else had moved it
    gate.set()
    s.certifier.wait(s)
    refused = [m for m in out if m["type"] == "refused"]
    assert refused and "changed while the way out was certified (moved)" in refused[0]["message"]
    assert s.motion.plan is None


def test_inside_the_space_go_is_certified_at_once_in_the_background_too(rig_json, stopping):
    s = stopping(Live(rig_json, (out := []).append, powered=True, seed=0, background=True))
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": s.plant.home.tolist(), "speed": 1}, page=2)
    assert not s.certifier.busy and [m["to"] for m in out if m["type"] == "planned"] == [2]


def test_a_paused_session_parks_its_walk_in_the_worker(rig_json):
    s = Live(rig_json, lambda m: None, seed=0, background=True)
    assert s.certifier.worker is not None
    g = s.certifier.worker.gate
    try:
        assert g.is_set()
        s.gate.pause(True)  # the user's Pause (hwc.serve.gate): the worker holds at its walk's next sample
        assert not g.is_set()
        s.gate.pause(False)
        assert g.is_set()
        s.gate.watch(False)  # nobody watching: parked too
        assert not g.is_set()
    finally:
        s.stop()  # a stopping session opens it for good, even after a failed assert (the worker is the process's: later tests wait on it)
    assert g.is_set()


def test_a_walk_not_started_says_what_it_waits_for_and_a_cancelled_one_never_starts(rig_json, stopping):
    """Not "starting" for minutes: the worker's build, a pause or the call before it (host/worker.py
    waiting); a call cancelled while it waited is skipped, not walked."""
    s = stopping(Live(rig_json, lambda m: None, seed=0, background=True))
    w = s.certifier.worker
    t0 = time.time()
    while not w.ready:
        assert time.time() - t0 < 120, "the worker never built"
        time.sleep(0.05)
    w.gate.clear()
    try:
        f = w.call("move", s.plant.home, s.plant.home)
        assert w.waiting(f) == "paused"
        w.cancel(f)
    finally:
        w.gate.set()
    with pytest.raises(ValueError, match="cancelled before it started"):
        f.result(timeout=60)
    assert w.waiting(f) is None


@pytest.mark.parametrize("park", ["pause", "watch"])
def test_time_parked_is_not_counted_against_the_limit(fallen, monkeypatch, park):
    import host.safety.certify as certify
    s, gate = fallen(out := [])  # the worker's gate shut: the walk waits
    monkeypatch.setattr(certify, "WAY_OUT_S", 2.0)
    s.command({"type": "move", "target": s.plant.home.tolist(), "speed": 1}, page=4)
    s._commands()
    assert s.certifier.busy
    shut = s.gate.pause if park == "pause" else lambda v: s.gate.watch(not v)  # the user's Pause, or no page
    shut(True)  # the session polls nothing while it is parked
    time.sleep(3.0)  # past the limit, parked
    shut(False)  # opens the worker's gate too (Certifier._follow)
    s._commands()
    assert s.certifier.busy and not [m for m in out if m["type"] == "refused"]  # the parked time not counted
    monkeypatch.setattr(certify, "WAY_OUT_S", 60.0)
    s.certifier.wait(s)
    assert [m["to"] for m in out if m["type"] == "planned"] == [4]


def test_a_stop_drops_what_waited_for_the_way_out(fallen):
    """A target deferred behind a pending way out (live.later) does not act before or after a Stop
    (review of b4): it is dropped and its page told, as those still in the inbox are."""
    s, gate = fallen(out := [])
    s.command({"type": "mode", "mode": "stream"}, page=5)
    s._commands()
    s.command({"type": "stream", "target": (s.plant.home + [4, 0, 0, 0, 0, 0]).tolist()}, page=5)
    s._commands()
    assert [m["type"] for _, m in s.later] == ["stream"]
    s.command({"type": "power", "action": "stop"}, page=6)
    s._commands()
    assert not s.later and s.held is None
    refused = [(m["re"], m.get("to"), m["message"]) for m in out if m["type"] == "refused"]
    assert ("stream", 5, "dropped: a Stop came after it") in refused
    assert s.runner.machine.status().state == "stopped"
    gate.set()
    s.certifier.wait(s)
