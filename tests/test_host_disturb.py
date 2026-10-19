"""The world's disturbances (host/disturb.py, host/profiles.py, host/response.py)
in the live session: each kind applies the wrench it says (a tap's impulse, a
force's moment arm, a torque's couple, a weight's body), the frames carry
what was applied and the response, a seed reproduces, refusals change nothing."""

import json

import numpy as np
import pytest

from host import profiles
from host.disturb import KINDS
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
    R, _ = p.plate_frame()
    lever = R @ np.array([0.1, 0, p.plate_top * 1e-3])
    assert np.array(d["applied"]["torque"]) == pytest.approx(np.cross(lever, [0, 0, -2.0]), rel=1e-3, abs=1e-5)
    _frame(live, 0.1)
    live._apply({"type": "sim", "action": "disturb", "kind": "twist", "shape": "push", "size": 0.3, "rise": 0,
                 "hold": 0.01, "axis": "roll"})
    d = _frame(live, 0.005)
    assert d["applied"]["force"] == pytest.approx([0, 0, 0], abs=1e-12)
    assert np.array(d["applied"]["torque"]) == pytest.approx(R @ [0.3, 0, 0], rel=1e-4, abs=1e-4)


def test_a_weight_is_carried_and_taken_off(live):
    p = live.plant
    z0 = p.pose()[2]
    live._apply({"type": "sim", "action": "disturb", "kind": "weight", "mass": 0.3, "at": [0, 0]})
    d = _frame(live, 1.0)
    assert d["weight"]["mass"] == 0.3 and d["weight"]["height"] > 0
    assert p.m.body_mass[p.ext.body] == 0.3 and p.pose()[2] < z0  # it sags under 2.9 N
    live._apply({"type": "sim", "action": "undisturb"})
    d = _frame(live, 1.0)
    assert d["weight"] is None and p.m.body_mass[p.ext.body] == 0 and abs(p.pose()[2] - z0) < 0.01


def test_refused_disturbances_change_nothing(live):
    n = len(live.disturber.events)
    for bad in ({"kind": "hammer"}, {"kind": "tap", "size": 5.0}, {"kind": "tap", "at": [200, 0]},
                {"kind": "push", "dir": [0, 0, 0]}, {"kind": "weight", "mass": 3}, {"kind": "tap", "bogus": 1},
                {"kind": "sine", "f": 1e4}):
        with pytest.raises(ValueError):
            live._apply({"type": "sim", "action": "disturb", **bad})
    assert len(live.disturber.events) == n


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
        assert len(f["sim"]["disturb"]["events"]) == len(KINDS)
        assert next(e for e in f["sim"]["disturb"]["events"] if e["kind"] == "wind")["seed"] >= 0
    assert runs[0] == runs[1]
