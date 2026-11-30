"""The world's disturbances (host/disturb.py, host/profiles.py, host/response.py)
in the live session: each kind applies the wrench it says (a tap's impulse, a
force's moment arm, a torque's couple, a weight's body), the frames carry
what was applied and the response, a seed reproduces, refusals change nothing."""

import json

import numpy as np
import pytest

from host import profiles
from host import disturb
from host.kinds import KINDS
from host.live import Live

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
def live(rig_json):
    s = Live(rig_json, lambda m: None, powered=True, seed=5)
    s.runner.advance(0.3)
    return s


def _frame(live, seconds):
    live.runner.advance(live.plant.t + seconds)
    live._power()
    return live._frame()["sim"]["disturb"]


def test_a_tap_gives_its_impulse_at_its_point_and_is_tracked(live):
    _frame(live, 0.05)
    live._apply({"type": "sim", "action": "disturb", "kind": "tap", "size": 0.08, "at": [90, -30], "dir": [0, 0, -1]})
    d = _frame(live, 0.004)
    ev = d["events"][-1]
    assert ev["kind"] == "tap" and ev["unit"] == "N·s" and ev["at"] == [90.0, -30.0]
    J = np.array(d["applied"]["force"]) * d["applied"]["dt"]  # mean over the frame × its time: the tap's impulse
    assert J == pytest.approx([0, 0, -0.08], abs=1e-7)  # 5 digits a frame
    for _ in range(40):
        d = _frame(live, 0.1)
        if d["events"][-1]["metrics"]["done"]:
            break
    m = d["events"][-1]["metrics"]
    assert m["done"] and m["survived"] and m["peakMm"] > 0.005 and m["settle"] is not None and m["fault"] is None


def test_a_force_off_center_has_its_moment_and_a_torque_is_a_couple(live):
    p = live.plant
    live._apply({"type": "sim", "action": "disturb", "kind": "push", "size": 2.0, "rise": 0, "hold": 0.01,
                 "at": [100, 0], "dir": [0, 0, -1]})
    d = _frame(live, 0.005)
    assert d["events"][-1]["now"] == pytest.approx(2.0)  # its own load now, along its dir
    R, _ = p.plate_frame()
    lever = R @ np.array([0.1, 0, p.plate_top * 1e-3])
    assert np.array(d["applied"]["torque"]) == pytest.approx(np.cross(lever, [0, 0, -2.0]), rel=1e-3, abs=1e-5)
    _frame(live, 0.1)
    live._apply({"type": "sim", "action": "disturb", "kind": "twist", "shape": "push", "size": 0.3, "rise": 0,
                 "hold": 0.01, "axis": "roll"})
    d = _frame(live, 0.005)
    assert d["events"][-1]["now"] == pytest.approx(0.3)
    assert d["applied"]["force"] == pytest.approx([0, 0, 0], abs=1e-12)
    assert np.array(d["applied"]["torque"]) == pytest.approx(R @ [0.3, 0, 0], rel=1e-4, abs=1e-4)


def test_a_weight_is_carried_and_taken_off(live):
    p = live.plant
    z0 = p.pose()[2]
    live._apply({"type": "sim", "action": "disturb", "kind": "weight", "mass": 0.3, "at": [40, -10]})
    d = _frame(live, 1.0)
    assert d["weight"]["mass"] == 0.3 and d["weight"]["xy"] == pytest.approx([40, -10])  # mm, as drawn
    assert d["weight"]["height"] == pytest.approx(2 * d["weight"]["radius"]) and d["events"][-1]["now"] is None
    assert p.m.body_mass[p.ext.body] == 0.3 and p.pose()[2] < z0  # it sags under 2.9 N
    assert d["events"][-1]["metrics"]["survived"]  # settled about its sag
    live._apply({"type": "sim", "action": "undisturb"})
    d = _frame(live, 0.01)
    assert d["weight"] is None and p.m.body_mass[p.ext.body] == 0
    assert not d["events"][-1]["metrics"]["done"]  # lifted: open again, settling from the lift
    for _ in range(40):
        if (d := _frame(live, 0.1))["events"][-1]["metrics"]["done"]:
            break
    assert d["events"][-1]["metrics"]["survived"] and abs(p.pose()[2] - z0) < 0.01
    live._apply({"type": "sim", "action": "disturb", "kind": "weight", "mass": 0.3, "at": [40, -10]})
    _frame(live, 1.0)
    live._apply({"type": "sim", "action": "disturb", "kind": "weight", "mass": 6.0, "at": [-40, 10]})  # replaced
    d = _frame(live, 1.0)
    first, second = d["events"][-2]["metrics"], d["events"][-1]["metrics"]
    assert first["done"] and first["survived"] and second["peakMm"] > first["peakMm"]  # the 6 kg's sag is not the first's
    live._apply({"type": "sim", "action": "undisturb"})


def test_the_motion_space_a_response_is_judged_in_has_the_meshes():
    from twin.space import Space
    s = Space()
    assert disturb.nominal(s, [0] * 6)
    assert not disturb.nominal(s, [0, 0, -32, 0, 0, 0])  # a joint past its range (R1 −25.7° at z −30.25: the 108.6 mm crank)
    assert not disturb.nominal(s, [84.0, -7.5, 13.5, -12.4, -3.2, 4.8])  # it closes, every joint holds: parts too near
    assert disturb.nominal(s, [0] * 6)  # each from zero, whatever was checked before


def test_the_first_event_has_its_baseline_window(rig_json):
    s = Live(rig_json, lambda m: None, powered=True, seed=5)
    for _ in range(20):  # frames before any disturbance feed the window (host/report.py)
        s.runner.advance(s.plant.t + 0.02)
        s._power()
        s._frame()
    assert s.disturber is not None
    assert len(s.disturber.events) == 0 and len(s.disturber.recent) > 5


def test_refused_disturbances_change_nothing(live):
    n = len(disturb.of(live, space=False).events)
    for bad in ({"kind": "hammer"}, {"kind": "tap", "size": 25.0}, {"kind": "tap", "at": [200, 0]},
                {"kind": "push", "dir": [0, 0, 0]}, {"kind": "weight", "mass": 11}, {"kind": "tap", "bogus": 1},
                {"kind": "sine", "f": 1e4}, {"kind": "wind", "size": 80.0, "mean": 2.0},  # its peak past 300 N
                {"kind": "tap", "size": True}, {"kind": "weight", "mass": True}, {"kind": "tap", "label": "x" * 999},
                {"kind": "chirp", "T": 60, "f1": 60}):
        with pytest.raises(ValueError):
            live._apply({"type": "sim", "action": "disturb", **bad})
    assert len(disturb.of(live, space=False).events) == n


def test_every_kind_runs_and_a_seed_reproduces(rig_json):
    runs = []
    for _ in range(2):
        s = Live(rig_json, lambda m: None, powered=True, seed=9)
        s.runner.advance(0.2)
        for kind, k in KINDS.items():  # each short, one after the other (4 slots)
            short = {f: v for f, v in (("T", 0.5), ("hold", 0.2)) if f in k}
            s._apply({"type": "sim", "action": "disturb", "kind": kind, **short})
            s.runner.advance(s.plant.t + 0.3)
        s.runner.advance(s.plant.t + 0.3)
        f = s._frame()
        f.pop("w")
        runs.append(json.dumps(f, sort_keys=True, default=str))
        assert s.disturber is not None
        assert len(s.disturber.events) == len(KINDS) and len(f["sim"]["disturb"]["events"]) == disturb.KEEP
        assert next(e for e in f["sim"]["disturb"]["events"] if e["kind"] == "wind")["seed"] >= 0
    assert runs[0] == runs[1]


def test_responses_are_sampled_on_the_simulated_clock(rig_json):
    """The same tap answered the same whatever the frames' cadence (2.5 ms samples, not ~60 Hz frames)."""
    out = []
    for frames in (0.004, 0.05):
        s = Live(rig_json, lambda m: None, powered=True, seed=5)
        s.runner.advance(0.3)
        s._apply({"type": "sim", "action": "disturb", "kind": "tap", "size": 0.1})
        assert s.disturber is not None
        while not s.disturber.events[-1]["response"].done:
            s.runner.advance(s.plant.t + frames)
            s._frame()
        out.append(s.disturber.events[-1]["response"].metrics())
    assert out[0] == out[1] and out[0]["peakT"] < 0.012 and out[0]["inSpace"] is True


def test_undisturb_takes_every_load_off_and_a_rebuilt_machine_drops_the_old(rig_json):
    live = Live(rig_json, lambda m: None, powered=True, seed=5)  # its own: its sim reset leaves the machine off the stable home the shared one's tests start from (audit A67)
    live.runner.advance(0.3)
    p = live.plant
    live._apply({"type": "sim", "action": "disturb", "kind": "weight", "mass": 0.2, "at": [50, 0]})
    for _ in range(70):  # the weight's event pushed out of the list
        live._apply({"type": "sim", "action": "disturb", "kind": "tap", "size": 0.001})
        live.runner.advance(p.t + 0.003)
    live._apply({"type": "sim", "action": "disturb", "kind": "push", "hold": 5.0})
    live._apply({"type": "sim", "action": "undisturb"})
    assert p.m.body_mass[p.ext.body] == 0 and not p.ext.X[:, 0].any()
    live._apply({"type": "sim", "action": "disturb", "kind": "weight", "mass": 0.2, "at": [50, 0]})
    live._apply({"type": "sim", "action": "reset"})
    d = disturb.of(live, space=False)  # not kept (nor snapshotted) with the old plant
    assert d.plant is live.plant and not d.events and live.plant.ext.puck is None


def _run_response(f, patch=None):
    """A Response sampled by 1 ms until done, its check answered with the future `f`."""
    from host.response import Response
    r = Response(0.0, 0.01)
    for k in range(1, 3000):
        t = k * 1e-3
        r.sample(t, [1.0, 0, 0, 0, 0, 0] if t < 0.02 else [0.0] * 6, 0.1, None, None, [1.0, 0, 0, 0, 0, 0], lambda q: f)
        if patch is not None and r.checking:
            patch(f)
        if r.done:
            break
    return r, t


def test_a_response_waits_for_the_workers_answer_and_unknown_is_not_survived(monkeypatch):
    """A check answers later (a Future: the certify worker): done once settled and answered; one never answered
    (wall time past CHECK_WAIT_S, or failed) leaves the space unknown and survived None, not True."""
    from concurrent.futures import Future

    from host import response
    for answer, ok in ((False, False), (True, True)):
        r, t = _run_response(Future(), lambda f, a=answer: f.done() or f.set_result(a))
        assert r.done and r.space is ok and not r.checking and t < 0.6  # done once settled
        assert r.survived() is (True if ok else False) and r.metrics()["inSpace"] is ok
    monkeypatch.setattr(response, "CHECK_WAIT_S", 0.0)  # never answered: late at the next sample
    r, t = _run_response(Future())
    assert r.done and r.space is None and r.survived() is None and r.metrics()["survived"] is None
    f = Future()
    f.set_exception(RuntimeError("the worker died"))
    r, t = _run_response(f)
    assert r.done and r.survived() is None
    r, t = _run_response(Future(), lambda f: f.set_result(False) if not f.done() else None)  # out of the space is still out
    assert r.survived() is False


def test_a_response_in_flight_snapshots_and_asks_again_when_restored():
    """host/snapshot.py cloudpickles the session: a check's Future is not state (it cannot be pickled)."""
    from concurrent.futures import Future

    import cloudpickle

    from host.response import Response
    r = Response(0.0, 0.01)
    r.sample(0.001, [1.0, 0, 0, 0, 0, 0], 0.1, None, None, [1.0, 0, 0, 0, 0, 0], lambda q: Future())
    assert r.checking and r.pending is None
    b = cloudpickle.loads(cloudpickle.dumps(r))
    assert not b.checking and list(b.pending) == [1.0, 0, 0, 0, 0, 0] and b.last_check == -np.inf


def test_the_worker_answers_the_space_checks_and_the_session_thread_runs_no_mesh_query(rig_json, tmp_path, stopping):
    from host import snapshot
    s = stopping(Live(rig_json, lambda m: None, powered=True, seed=3, background=True))
    s.certifier.worker.call("inside", [0.0] * 6).result(timeout=300)  # the worker built: its answers are not late
    s.runner.advance(0.3)
    s._apply({"type": "sim", "action": "disturb", "kind": "tap", "size": 0.1})
    assert s.disturber.space is None  # the worker's: no Space of its own on the session thread
    r = s.disturber.events[-1]["response"]
    while not r.checking:  # a check in flight: the session still snapshots
        s.runner.advance(s.plant.t + 0.005)
        s._frame()
    snapshot.save(s, tmp_path / "s.pkl")
    while not r.done:
        s.runner.advance(s.plant.t + 0.05)
        s._frame()
    assert r.metrics()["inSpace"] is True and r.survived() is True


def test_the_sampler_reads_the_plant_without_touching_it(live):
    """host/readout.py: the same numbers as a synced plant, bit for bit, and no write into d.xmat/xpos (a read at
    another step would change what the next step's plate-frame load rotates by: the trajectory)."""
    from host.readout import Readout
    p = live.plant
    live.runner.advance(p.t + 0.05)
    assert not p.synced  # a step leaves the body poses one step old
    rd = Readout(p)
    xmat, xpos = p.d.xmat.copy(), p.d.xpos.copy()
    pose, ball = rd.read()
    assert not p.synced and np.array_equal(p.d.xmat, xmat) and np.array_equal(p.d.xpos, xpos)
    assert np.array_equal(pose, p.pose())  # the plant's own read (balance/reads.py: a scratch copy, the same numbers)
    if p.placed:
        assert ball is not None
        assert np.array_equal(ball, p.ball_state()["pos"][:2])


def test_reading_the_plant_does_not_move_it(rig_json):
    """Page frames, the sampler, anyone's pose()/ball_state(): the trajectory under a plate-frame load is bit-equal
    however often the plant is read (balance/reads.py: reads compute on a scratch MjData; before, a read refreshed
    d.xmat that the next step's load rotated by: ~1e-11 apart)."""
    out, stop = [], None
    for chunk in (None, 0.0005):
        s = Live(rig_json, lambda m: None, powered=True, seed=5)
        s.runner.advance(0.2)
        s._apply({"type": "sim", "action": "disturb", "kind": "push"})
        if chunk is None:
            s.runner.advance(s.plant.t + 0.4)
            stop = s.plant.t  # where the clean run ended: the other ends on the same step
        else:
            assert stop is not None  # the clean run (chunk None) came first
            while s.plant.t < stop - s.plant._dt:
                s.runner.advance(min(s.plant.t + chunk, stop - s.plant._dt / 2))
                s.plant.pose()
                s.plant.ball_state()
        out.append((s.plant.d.qpos.copy(), s.plant.d.qvel.copy(), s.plant.s))
    assert out[0][2] == out[1][2] and np.array_equal(out[0][0], out[1][0]) and np.array_equal(out[0][1], out[1][1])
