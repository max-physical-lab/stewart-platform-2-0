"""The world's disturbances (host/world/disturb.py, host/world/profiles.py, host/world/response.py) on the simulated machine as the emulator serves
them (host/emu/worldwire.py, in this process: tests/simworld.py): each kind applies the wrench it says (a tap's impulse, a force's
moment arm, a torque's couple, a weight's body), the reports carry what was applied and the response, a seed reproduces, refusals
change nothing."""

import json

import numpy as np
import pytest

from host.world import profiles
from host.world import disturb
from host.world.recipes import KINDS
from host.world.response import Response
from tests.simworld import World

DT = 1e-4


def test_each_shape_has_its_magnitude():
    s, k, T = profiles.series("tap", {"ms": 2.0}, DT)
    assert k == 1 and len(s) == 20 and s.sum() * k * DT == pytest.approx(1, abs=1e-12)  # unit impulse
    s, k, T = profiles.series("push", {"rise": 0.1, "hold": 1.0}, DT)
    assert s.max() == pytest.approx(1) and T == pytest.approx(1.2, abs=k * DT) and s[0] < 0.01
    s, k, T = profiles.series("chirp", {"f0": 0.5, "f1": 30, "T": 20}, DT)
    assert k == 5 and 1 / (30 * k * DT) >= 40 and abs(s).max() <= 1  # ≥ 40 rows a cycle at 30 Hz
    w1 = profiles.series("wind", {"T": 4, "mean": 0.0, "lo": 0.5, "hi": 5, "seed": 3}, DT)[0]
    w2 = profiles.series("wind", {"T": 4, "mean": 0.0, "lo": 0.5, "hi": 5, "seed": 3}, DT)[0]
    w3 = profiles.series("wind", {"T": 4, "mean": 0.0, "lo": 0.5, "hi": 5, "seed": 4}, DT)[0]
    assert np.array_equal(w1, w2) and not np.array_equal(w1, w3)
    spec = np.abs(np.fft.rfft(w1)) ** 2
    f = np.fft.rfftfreq(len(w1), 10 * DT)
    assert spec[(f < 0.4) | (f > 5.5)].sum() < 0.02 * spec.sum()  # band-limited (the fades leak a little)


@pytest.fixture(scope="module")
def world():
    w = World(seed=5)
    w.advance(0.3)
    return w


def _applied(w, n=2) -> np.ndarray:
    """The impulse (N·s) the next `n` reports applied: each says its mean force over its own span (a tap may straddle one)."""
    ds = [w.report()["disturb"] for _ in range(n)]
    return np.sum([np.array(d["applied"]["force"]) * d["applied"]["dt"] for d in ds], axis=0)


def test_a_tap_gives_its_impulse_at_its_point_and_is_tracked(world):
    w = world
    w.report()
    assert "id" in w.disturb(kind="tap", size=0.08, at=[90, -30], dir=[0, 0, -1])
    J = _applied(w)
    ev = w.reports[-1]["disturb"]["events"][-1]
    assert ev["kind"] == "tap" and ev["unit"] == "N·s" and ev["at"] == [90.0, -30.0]
    assert J == pytest.approx([0, 0, -0.08], abs=1e-6)  # 5 digits a report
    for _ in range(40):
        d = w.advance(0.1)["disturb"]
        if d["events"][-1]["metrics"]["done"]:
            break
    m = d["events"][-1]["metrics"]
    assert m["done"] and m["survived"] and m["peakMm"] > 0.005 and m["settle"] is not None and m["fault"] is None


def test_a_force_off_center_has_its_moment_and_a_torque_is_a_couple(world):
    w, p = world, world.plant
    w.disturb(kind="push", size=2.0, rise=0, hold=0.2, at=[100, 0], dir=[0, 0, -1])
    d = w.report()["disturb"]
    assert d["events"][-1]["now"] == pytest.approx(2.0)  # its own load now, along its dir
    R, _ = p.plate_frame()
    lever = R @ np.array([0.1, 0, p.plate_top * 1e-3])
    assert np.array(d["applied"]["nowTorque"]) == pytest.approx(np.cross(lever, [0, 0, -2.0]), rel=1e-3, abs=1e-5)
    w.advance(0.3)
    w.disturb(kind="twist", shape="push", size=0.3, rise=0, hold=0.2, axis="roll")
    d = w.report()["disturb"]
    assert d["events"][-1]["now"] == pytest.approx(0.3)
    R, _ = p.plate_frame()
    assert d["applied"]["now"] == pytest.approx([0, 0, 0], abs=1e-12)
    assert np.array(d["applied"]["nowTorque"]) == pytest.approx(R @ [0.3, 0, 0], rel=1e-4, abs=1e-4)
    w.advance(0.3)


def test_a_weight_is_carried_and_taken_off(world):
    w, p = world, world.plant
    z0 = p.pose()[2]
    w.disturb(kind="weight", mass=0.3, at=[40, -10])
    d = w.advance(1.0)["disturb"]
    assert d["weight"]["mass"] == 0.3 and d["weight"]["xy"] == pytest.approx([40, -10])  # mm, as drawn
    assert d["weight"]["height"] == pytest.approx(2 * d["weight"]["radius"]) and d["events"][-1]["now"] is None
    assert p.m.body_mass[p.ext.body] == 0.3 and p.pose()[2] < z0  # it sags under 2.9 N
    assert d["events"][-1]["metrics"]["survived"]  # settled about its sag
    w.undisturb()
    d = w.report()["disturb"]
    assert d["weight"] is None and p.m.body_mass[p.ext.body] == 0
    assert not d["events"][-1]["metrics"]["done"]  # lifted: open again, settling from the lift
    for _ in range(40):
        if (d := w.advance(0.1)["disturb"])["events"][-1]["metrics"]["done"]:
            break
    assert d["events"][-1]["metrics"]["survived"] and abs(p.pose()[2] - z0) < 0.01
    w.disturb(kind="weight", mass=0.3, at=[40, -10])
    w.advance(1.0)
    w.disturb(kind="weight", mass=6.0, at=[-40, 10])  # replaced
    d = w.advance(1.0)["disturb"]
    first, second = d["events"][-2]["metrics"], d["events"][-1]["metrics"]
    assert first["done"] and first["survived"] and second["peakMm"] > first["peakMm"]  # the 6 kg's sag is not the first's
    w.undisturb()


def test_the_motion_space_a_response_is_judged_in_has_the_meshes():
    from space.runtime import Space

    s = Space()
    assert disturb.nominal(s, [0] * 6)
    assert not disturb.nominal(s, [0, 0, -32, 0, 0, 0])  # a joint past its range (R1 −25.7° at z −30.25: the 108.6 mm crank)
    assert not disturb.nominal(s, [84.0, -7.5, 13.5, -12.4, -3.2, 4.8])  # it closes, every joint holds: parts too near
    assert disturb.nominal(s, [0] * 6)  # each from zero, whatever was checked before


def test_the_first_event_has_its_baseline_window():
    w = World(seed=5)
    w.advance(0.4)  # the reports before any disturbance feed the window (host/emu/worldwire.py pump)
    assert len(w.wire.d.events) == 0 and len(w.wire.d.recent) > 5


def test_refused_disturbances_change_nothing(world):
    n = len(world.wire.d.events)
    for bad in (
        {"kind": "hammer"},
        {"kind": "tap", "size": 25.0},
        {"kind": "tap", "at": [200, 0]},
        {"kind": "push", "dir": [0, 0, 0]},
        {"kind": "weight", "mass": 11},
        {"kind": "tap", "bogus": 1},
        {"kind": "sine", "f": 1e4},
        {"kind": "wind", "size": 80.0, "mean": 2.0},  # its peak past 300 N
        {"kind": "tap", "size": True},
        {"kind": "weight", "mass": True},
        {"kind": "tap", "label": "x" * 999},
        {"kind": "chirp", "T": 60, "f1": 60},
    ):
        assert "refused" in world.disturb(**bad), bad
    assert len(world.wire.d.events) == n


def test_every_kind_runs_and_a_seed_reproduces():
    runs = []
    for _ in range(2):
        w = World(seed=9)
        w.advance(0.2)
        for kind, k in KINDS.items():  # each short, one after the other (4 slots)
            short = {f: v for f, v in (("T", 0.5), ("hold", 0.2)) if f in k}
            assert "id" in w.disturb(kind=kind, **short), kind
            w.advance(0.3)
        r = w.advance(0.3)
        assert r is not None
        runs.append(json.dumps(r, sort_keys=True, default=str))
        assert len(r["disturb"]["events"]) == disturb.KEEP  # the frame lists the newest KEEP (older applied events are kept off the list)
        assert next(e for e in r["disturb"]["events"] if e["kind"] == "wind")["seed"] >= 0
    assert runs[0] == runs[1]


def test_undisturb_takes_every_load_off():
    w = World(seed=5)  # its own: the loads it leaves are no other test's start
    w.advance(0.3)
    p = w.plant
    w.disturb(kind="weight", mass=0.2, at=[50, 0])
    for _ in range(70):  # the weight's event pushed out of the list
        w.disturb(kind="tap", size=0.001)
        w.advance(0.003)
    w.disturb(kind="push", hold=5.0)
    w.undisturb()
    assert p.m.body_mass[p.ext.body] == 0 and not p.ext.X[:, 0].any()
    assert "refused" in w.undisturb(9999)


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
        w.disturb(kind="push")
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


def test_the_dock_presets_and_the_shapes_that_stay_are_in_hello():
    """The page's dock opens the host's presets and ends the loads the host says stay (hello.sim.disturb.dock): none copied on the page."""
    from host.world.recipes import GESTURES

    dock = disturb.hello()["dock"]
    assert dock["presets"] == {"hit": "tap", "hold": "press", "sine": "sine", "wind": "wind"}
    assert set(dock["presets"].values()) <= set(KINDS) | set(GESTURES)
    assert dock["stays"] == ["hold", "sine", "chirp"]
    assert dock["windS"] == KINDS["wind"]["T"]


def last_frame(report) -> dict:
    assert report is not None
    return report["disturb"]["events"][-1]


def test_a_ball_push_holds_for_its_hold_and_has_no_series_duration():
    """A ball's push: its hold is its duration (the frame's `hold`), T is None; a series keeps T and carries no `hold`."""
    w = World(seed=5)
    w.advance(0.2)
    w.plant.place_ball(xy_mm=(0.0, 0.0))
    w.advance(0.3)
    assert "id" in w.disturb(target="ball", kind="force", profile="hold", size=0.02, dir=[1, 0, 0], T=1.5)
    ev = w.wire.d.events[-1]
    assert ev["T"] is None and ev["hold"] == 1.5
    frame = last_frame(w.advance(0.01))
    assert frame["hold"] == 1.5 and frame["T"] is None
    w.undisturb()
    assert "id" in w.disturb(kind="push", size=2.0, rise=0, hold=0.2, at=[100, 0], dir=[0, 0, -1])
    assert w.wire.d.events[-1]["T"] == pytest.approx(0.2)
    frame = last_frame(w.advance(0.3))
    assert frame["T"] == pytest.approx(0.2) and "hold" not in frame


def test_a_ball_is_kept_only_when_one_was_placed():
    r = Response(0.0, 1.0, placed=False, settle=((0.0, 0.0), 5.0))
    assert r.fate == "none" and r.settle_ball is None
    r = Response(0.0, 1.0, placed=True, settle=((0.0, 0.0), 5.0))
    assert r.fate == "kept" and r.settle_ball == ((0.0, 0.0), 5.0)


def test_an_applied_hold_is_acting_in_the_frame_and_undisturb_reaches_it_past_later_events():
    """Phase 6 review: a Hold keeps acting after 64+ later events (the list used to cut it, so undisturb(None) missed it and End
    loads read 'no load acts' over a force still applied). The frame says `acting` over every event, and undisturb reaches it."""
    w = World(seed=5)  # its own: the loads it leaves are no other test's start
    w.advance(0.3)
    p = w.plant
    assert "id" in w.disturb(kind="press")  # a Held push (DOCK 'hold'): applied until undisturb
    w.advance(0.2)
    assert w.report()["disturb"]["acting"] is True and p.ext.X[:, 0].any()
    for _ in range(70):  # more events than the frame lists: the hold is cut from the list, not from the world
        w.disturb(kind="tap", size=0.001)
        w.advance(0.003)
    d = w.report()["disturb"]
    assert len(d["events"]) == disturb.KEEP and d["acting"] is True, "still acting, though no listed event is"
    assert p.ext.X[:, 0].any(), "the hold is still applied"
    assert w.undisturb() == {"ok": True} or "refused" not in w.undisturb()
    assert not p.ext.X[:, 0].any(), "undisturb(none) ends the hold it cut from the list"
    assert w.report()["disturb"]["acting"] is False


def test_a_frame_with_nothing_applied_says_so_whatever_the_list_shows():
    w = World(seed=5)
    w.advance(0.3)
    w.disturb(kind="tap", size=0.001)  # a tap ends on its own: listed, not acting
    w.advance(0.2)
    d = w.report()["disturb"]
    assert d["acting"] is False and not any(e["live"] for e in d["events"])
