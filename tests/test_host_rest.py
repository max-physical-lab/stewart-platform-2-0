"""A rest outside the motion space (the user's felix report, 2026-10-19): the
platform fell with its drives off (Release from yaw 15 lands at z −60.6,
yaw 32.3 from home) and Enable holds it where it lies (host/host.py), so the
host's target is that rest. It is outside the wall every command keeps to:
the sliders' ranges refuse it and Stream takes the way out into the space,
which ends in a stream anchored there. No Go reached it (tests/test_stream_chain.py:
one wall for a Go, a stream and the ranges). On felix the way out crawled at
the utility QoS class (Stream at "planning way out… 8 %" for minutes): it is
bounded in wall time (host/certify.py LIMIT), refused past it, and the
stream's targets meanwhile coalesce to the latest."""

import json
import time

import numpy as np

from balance.plant import ASSETS
from host.live import Live
from tests.session import drive, move_time

HOME = np.array(json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"], float)


def _ranges(s: Live, pose, out: list) -> dict:
    s._apply({"type": "ranges", "pose": list(map(float, pose))}, page=3)
    for _ in range(100):
        s._commands()
        got = [m for m in out if m["type"] == "ranges"]
        if got:
            return got[-1]
    raise AssertionError("no ranges reply")


def _fallen(s: Live) -> np.ndarray:
    """Released from yaw 15, enabled where it lies: the rest (host setpoint)."""
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": (HOME + [0, 0, 0, 0, 0, 15]).tolist(), "speed": 1}, page=3)
    drive(s, move_time(s) + 0.5)
    s._apply({"type": "power", "action": "release"})
    drive(s, 3.0)
    s._apply({"type": "power", "action": "enable"})
    f = drive(s, 0.5)
    rest = np.array(f["host"]["setpoint"])
    assert rest[2] - HOME[2] < -50 and rest[5] > 25  # fallen and yawed, as on felix (z −60.6, yaw 32.1)
    assert np.array_equal(f["host"]["target"], f["host"]["setpoint"])  # held where it lies: the host's target
    s._apply({"type": "mode", "mode": "move"})
    return rest


def test_a_fallen_rest_is_outside_and_stream_takes_the_way_into_the_space(rig_json):
    s = Live(rig_json, (out := []).append, powered=True, seed=0)
    rest = _fallen(s)
    assert s.safety.outside(rest) and "refused" in _ranges(s, rest, out)  # the bands: outside, truthfully
    s._apply({"type": "mode", "mode": "stream"}, page=3)  # the way into the space (inline here), then the stream
    assert s.entering is not None
    entry = s.entering.copy()
    drive(s, move_time(s) + 1.0)
    assert s.entering is None and s.safety.anchored
    assert np.abs(np.array(drive(s, 0.5)["sim"]["world"]) - entry).max() < 0.1
    assert "refused" not in _ranges(s, s.host.setpoint, out)


def test_a_way_out_past_its_wall_time_is_refused_and_stream_is_not_left_frozen(rig_json, monkeypatch, stopping):
    import host.certify as certify
    s = stopping(Live(rig_json, (out := []).append, powered=True, seed=0, background=True))
    rest = _fallen(s)
    w = s.certifier.worker
    w.gate.clear()  # the walk makes no progress (felix starved it): the session runs on
    try:
        s.command({"type": "mode", "mode": "stream"}, page=3)
        drive(s, 0.0)
        assert s.certifier.busy
        for dz in range(30):  # a slider at 60 Hz meanwhile: one target waits, the latest
            s.command({"type": "stream", "pose": (HOME + [0, 0, dz / 10, 0, 0, 0]).tolist()}, page=3)
        drive(s, 0.0)
        assert [m["type"] for _, m in s.later] == ["stream"] and s.later[0][1]["pose"][2] == HOME[2] + 2.9
        monkeypatch.setattr(certify, "LIMIT", 0.0)  # its wall time is up
        time.sleep(0.05)
        drive(s, 0.02)
    finally:
        w.gate.set()
    refused = [m for m in out if m["type"] == "refused"]
    assert refused[0]["re"] == "mode" and "over 0 s of wall time" in refused[0]["message"]
    assert not s.certifier.busy and s.mode == "move" and np.allclose(s.host.setpoint, rest, atol=1e-6)
    monkeypatch.setattr(certify, "LIMIT", 60.0)
    out.clear()
    s.command({"type": "mode", "mode": "stream"}, page=3)  # not frozen: the next try walks it
    t0 = time.time()
    while s.mode != "stream" or s.entering is not None or s.certifier.busy:
        assert time.time() - t0 < 120, f"no way in: {out[-3:]}"
        drive(s, 0.1)
    s.command({"type": "stream", "pose": (HOME + [0, 0, 3, 0, 0, 0]).tolist()}, page=3)
    t0 = time.time()
    while np.abs(np.array(drive(s, 0.2)["sim"]["world"]) - (HOME + [0, 0, 3, 0, 0, 0])).max() > 0.1:
        assert time.time() - t0 < 60, "the stream never arrived"


def test_a_mode_picked_while_it_climbs_out_is_refused_not_walked_on_the_session_thread(rig_json, stopping):
    """A way out under way (a Go's, walked in the worker and committed): its setpoint moves outside
    the space. Balance then planned a second way out inline, on the session thread: seconds of no
    frames, Stop behind it, no limit. It is refused at once, and a Stop in the same pass acts."""
    s = stopping(Live(rig_json, (out := []).append, powered=True, seed=0, background=True))
    _fallen(s)
    s.command({"type": "move", "target": HOME.tolist(), "speed": 0.3}, page=3)
    s._commands()
    s.certifier.wait(s)
    assert s.motion.plan is not None
    drive(s, 0.05)
    assert s.safety.outside(s.host.setpoint) and not s._still()

    def inline(*a, **k):
        raise AssertionError("a way out walked on the session thread")
    s.safety._way_out = inline
    s.command({"type": "mode", "mode": "balance"}, page=3)
    s._commands()  # refused in the pass that takes it: a Stop queued beside it drops it unread (host/inbox.py put)
    s.command({"type": "power", "action": "stop"}, page=3)
    s._commands()
    refused = [m for m in out if m["type"] == "refused"]
    assert [m["re"] for m in refused] == ["mode"] and "still on the way into the motion space" in refused[0]["message"]
    assert s.mode == "move" and s.runner.machine.status().state == "stopped" and not s.certifier.busy
