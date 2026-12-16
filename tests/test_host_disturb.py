"""The world's three hands (host/world/disturb.py, host/world/kinds.py, host/world/response.py) on the simulated machine as the emulator
serves it (host/emu/worldwire.py, in this process: tests/simworld.py): a hit gives its impulse, a drag its force at its point, a rotate
its couple; the reports carry what was applied and the response; a stream ends when the hand lets go or goes quiet; refusals change
nothing."""

import numpy as np
import pytest

from host.world import disturb, kinds
from host.world.response import Response
from tests.simworld import World

DT = 1e-4


def test_a_hit_is_a_unit_impulse_and_the_kinds_are_exactly_three():
    s, T = kinds.tap(DT)
    assert len(s) == 20 and s.sum() * DT == pytest.approx(1, abs=1e-12) and T == pytest.approx(2e-3)
    assert kinds.KINDS == ("drag", "rotate", "hit")  # the whole vocabulary


@pytest.fixture(scope="module")
def world():
    w = World(seed=5)
    w.advance(0.3)
    return w


def _applied(w, n=2) -> np.ndarray:
    """The impulse (N·s) the next `n` reports applied: each says its mean force over its own span (a hit may straddle one)."""
    ds = [w.report()["disturb"] for _ in range(n)]
    return np.sum([np.array(d["applied"]["force"]) * d["applied"]["dt"] for d in ds], axis=0)


def test_a_hit_gives_its_impulse_at_its_point_and_is_tracked(world):
    w = world
    w.report()
    assert "id" in w.disturb(kind="hit", size=0.08, point=[90, -30], dir=[0, 0, -1])
    J = _applied(w)
    ev = w.reports[-1]["disturb"]["events"][-1]
    assert (
        ev["kind"] == "hit"
        and ev["unit"] == "N·s"
        and ev["at"] == [90.0, -30.0]
        and ev["say"] == "Hit 0.08 N·s @ (90, −30)"
    )
    assert J == pytest.approx([0, 0, -0.08], abs=1e-6)  # 5 digits a report
    for _ in range(40):
        d = w.advance(0.1)["disturb"]
        if d["events"][-1]["metrics"]["done"]:
            break
    m = d["events"][-1]["metrics"]
    assert m["done"] and m["survived"] and m["peakMm"] > 0.005 and m["settle"] is not None and m["fault"] is None


def test_a_drag_is_its_streamed_force_off_center_and_a_rotate_is_a_couple(world):
    w, p = world, world.plant
    assert "id" in w.disturb(kind="drag", point=[100, 0])
    assert w.command_stream(vec=[3.0, 0.0, 0.0]) == {}
    d = w.report()["disturb"]
    ev = d["events"][-1]
    assert (
        ev["kind"] == "drag" and ev["live"] and ev["now"] == pytest.approx(3.0) and ev["size"] == pytest.approx(3.0)
    )  # its load now, along its dir
    R, _ = p.plate_frame()
    lever = R @ np.array([0.1, 0, p.plate_top * 1e-3])
    assert np.array(d["applied"]["nowTorque"]) == pytest.approx(np.cross(lever, [3.0, 0, 0]), rel=1e-3, abs=1e-5)
    w.command_stream(end=True)
    assert not w.report()["disturb"]["events"][-1]["live"]
    assert "id" in w.disturb(kind="rotate")
    w.command_stream(vec=[0.0, 0.0, -0.4])
    d = w.report()["disturb"]
    R, _ = p.plate_frame()
    assert d["events"][-1]["now"] == pytest.approx(0.4) and d["events"][-1]["axis"] == [0.0, 0.0, -1.0]
    assert d["applied"]["now"] == pytest.approx([0, 0, 0], abs=1e-12)
    assert np.array(d["applied"]["nowTorque"]) == pytest.approx(R @ [0, 0, -0.4], rel=1e-4, abs=1e-4)
    w.command_stream(end=True)
    w.advance(0.3)


def test_a_stream_is_held_to_its_cap_and_ends_when_the_hand_goes_quiet():
    w = World(seed=5)
    w.advance(0.3)
    w.disturb(kind="drag")
    w.command_stream(vec=[1e4, 0.0, 0.0])
    assert w.report()["disturb"]["events"][-1]["now"] == pytest.approx(kinds.STREAM["force"])
    w.advance(kinds.TTL + 0.1)  # no hand feeds it
    d = w.report()["disturb"]
    assert not d["events"][-1]["live"] and not w.plant.ext.X[:, 0].any()
    assert "refused" not in w.command_stream(end=True)  # ending what ended by itself is no error
    assert "refused" in w.command_stream(vec=[1.0, 0.0, 0.0])  # nothing to stream to


def test_a_hit_and_a_drag_on_the_ball():
    w = World(seed=5)
    w.advance(0.2)
    assert "refused" in w.disturb(kind="hit", target="ball", size=0.01)  # no ball yet
    w.plant.place_ball(xy_mm=(0.0, 0.0))
    w.advance(0.3)
    assert "id" in w.disturb(kind="hit", target="ball", size=0.01, dir=[1, 0, 0])
    assert w.plant.ball_state()["vel"][0] > 0  # kicked along +x
    assert "id" in w.disturb(kind="drag", target="ball")
    w.command_stream(vec=[0.01, 0.0, 0.0])
    assert w.plant.push[0] == pytest.approx(0.01)
    assert "refused" in w.disturb(kind="drag", target="ball")  # one force on the ball at a time
    w.command_stream(end=True)
    assert not w.plant.push.any()


def test_the_motion_space_a_response_is_judged_in_has_the_meshes():
    from space.runtime import Space

    s = Space()
    assert disturb.nominal(s, [0] * 6)
    assert not disturb.nominal(
        s, [0, 0, -32, 0, 0, 0]
    )  # a joint past its range (R1 −25.7° at z −30.25: the 108.6 mm crank)
    assert not disturb.nominal(s, [84.0, -7.5, 13.5, -12.4, -3.2, 4.8])  # it closes, every joint holds: parts too near
    assert disturb.nominal(s, [0] * 6)  # each from zero, whatever was checked before


def test_the_first_event_has_its_baseline_window():
    w = World(seed=5)
    w.advance(0.4)  # the reports before any disturbance feed the window (host/emu/worldwire.py pump)
    assert len(w.wire.d.events) == 0 and len(w.wire.d.recent) > 5


def test_refused_commands_change_nothing(world):
    n = len(world.wire.d.events)
    for bad in (
        {"kind": "hammer"},
        {"kind": "tap", "size": 0.05},  # the old recipes are gone
        {"kind": "hit"},
        {"kind": "hit", "size": 25.0},
        {"kind": "hit", "size": 0.05, "point": [200, 0]},
        {"kind": "hit", "size": 0.05, "dir": [0, 0, 0]},
        {"kind": "hit", "size": True},
        {"kind": "hit", "size": 0.05, "bogus": 1},
        {"kind": "drag", "size": 5.0},  # a stream's level is streamed
        {"kind": "rotate", "target": "ball"},
        {"kind": "rotate", "point": [0, 0]},
        {"kind": "drag", "target": "table"},
        {"kind": "drag", "profile": "hold"},
    ):
        assert "refused" in world.disturb(**bad), bad
    assert len(world.wire.d.events) == n


def test_the_sampler_reads_the_plant_without_touching_it(world):
    """host/world/readout.py: the same numbers as a synced plant, bit for bit, and no write into d.xmat/xpos (a read at
    another step would change what the next step's plate-frame load rotates by: the trajectory)."""
    from host.world.readout import Readout

    p = world.plant
    world.sim.runner.advance(p.t + 0.05)
    assert not p.reads.synced  # a step leaves the body poses one step old
    rd = Readout(p)
    xmat, xpos = p.d.xmat.copy(), p.d.xpos.copy()
    pose, ball = rd.read()
    assert not p.reads.synced and np.array_equal(p.d.xmat, xmat) and np.array_equal(p.d.xpos, xpos)
    assert np.array_equal(pose, p.pose())  # the plant's own read (plant/reads.py: a scratch copy, the same numbers)
    if p.placed:
        assert ball is not None
        assert np.array_equal(ball, p.ball_state()["pos"][:2])


def test_reading_the_plant_does_not_move_it():
    """Page frames, the sampler, anyone's pose()/ball_state(): the trajectory under a plate-frame load is bit-equal
    however often the plant is read (plant/reads.py: reads compute on a scratch MjData; before, a read refreshed
    d.xmat that the next step's load rotated by: ~1e-11 apart)."""
    out, stop = [], None
    for chunk in (None, 0.0005):
        w = World(seed=5)
        p, run = w.plant, w.sim.runner
        run.advance(0.2)
        w.disturb(kind="rotate")
        w.command_stream(vec=[0.0, 0.0, 1.0])
        if chunk is None:
            run.advance(p.t + 0.4)
            stop = p.t  # where the clean run ended: the other ends on the same step
        else:
            assert stop is not None  # the clean run (chunk None) came first
            while p.t < stop - p._dt:
                run.advance(min(p.t + chunk, stop - p._dt / 2))
                p.pose()
                p.ball_state()
        out.append((p.d.qpos.copy(), p.d.qvel.copy(), p.s))
    assert out[0][2] == out[1][2] and np.array_equal(out[0][0], out[1][0]) and np.array_equal(out[0][1], out[1][1])


def test_hello_says_the_hands_caps_and_nothing_else_to_choose():
    """The page's hands read their caps from hello.sim.disturb.gesture (none copied on the page); there are no presets to offer."""
    h = disturb.hello()
    assert set(h) == {"sample", "gesture"}
    assert h["gesture"] == {"stream": kinds.STREAM, "hit": kinds.HIT, "ttl": kinds.TTL}


def test_a_ball_is_kept_only_when_one_was_placed():
    r = Response(0.0, 1.0, placed=False, settle=((0.0, 0.0), 5.0))
    assert r.fate == "none" and r.settle_ball is None
    r = Response(0.0, 1.0, placed=True, settle=((0.0, 0.0), 5.0))
    assert r.fate == "kept" and r.settle_ball == ((0.0, 0.0), 5.0)


def test_a_frame_with_nothing_applied_says_so_whatever_the_list_shows():
    w = World(seed=5)
    w.advance(0.3)
    w.disturb(kind="hit", size=0.001)  # a hit ends on its own: listed, not acting
    w.advance(0.2)
    d = w.report()["disturb"]
    assert not any(e["live"] for e in d["events"]) and not w.plant.ext.X[:, 0].any()
