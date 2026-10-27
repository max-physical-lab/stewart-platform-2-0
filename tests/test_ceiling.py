"""catching/ceiling.py, the tilt-cap screen: its name parse, the lift (table, REACH, L_PHI, steer's caps) applied to this process only,
the aim law and the heave depth following REACH, and the plant watch's counts."""

import json
import math
from types import SimpleNamespace

import mujoco
import numpy as np
import pytest

from catching import ceiling, coslide, shield, steer, tiltcap
from catching.machine import assets


def test_parse():
    assert ceiling.parse("t18m4h12") == (18.0, 4.0, 12.0, 18.0)
    assert ceiling.parse("t18m4h12n8") == (18.0, 4.0, 12.0, 8.0)
    for bad in ("t18", "18m4h12", "t18m4h", ""):
        with pytest.raises(ValueError):
            ceiling.parse(bad)


@pytest.fixture
def lifted(tmp_path, monkeypatch):
    """A fake 18° table (every node at the certified ceiling is 18) in place of the built one, the caches and constants restored after."""
    ms = assets()[1]
    tab = ms["home"]["tilt"]
    fake = {"cap": np.where(np.asarray(tab["cap"]) >= ceiling.CERT - 1e-9, 18.0, tab["cap"]).tolist()}
    f = tmp_path / "tilt18.json"
    f.write_text(json.dumps(fake))
    monkeypatch.setattr(ceiling, "TABLE", f)
    monkeypatch.setattr(ceiling, "_ON", [None])
    monkeypatch.setitem(ms["home"], "tilt", dict(tab))  # (apply replaces the dict's cap and cap_max: the copy takes it)
    for mod, name in ((tiltcap, "REACH"), (tiltcap, "NEED"), (shield, "L_PHI"), (steer, "TILT_MAX"), (steer, "TILT_HI")):
        monkeypatch.setattr(mod, name, getattr(mod, name))
    tiltcap._T[:] = [None, None]
    yield ms
    tiltcap._T[:] = [None, None]


def test_apply_lifts_the_caps_and_only_once(lifted):
    before = float(np.max(lifted["home"]["tilt"]["cap"]))
    ceiling.apply("t12m8h12n6")
    assert before == pytest.approx(8.0)
    t = lifted["home"]["tilt"]
    assert t["cap_max"] == 12.0 and float(np.max(t["cap"])) == 12.0
    assert tiltcap.REACH == 12.0 and tiltcap.NEED == 6.0 and shield.L_PHI == 12.0
    assert steer.TILT_MAX == pytest.approx(math.sin(math.radians(8.0))) and steer.TILT_HI == pytest.approx(math.sin(math.radians(12.0)))
    assert shield.Envelope.from_motion_space(lifted).cap.max() == 12.0  # the shield reads it
    home = np.array([*map(float, lifted["home"]["pose"][:3]), 0.0, 0.0, 0.0])
    assert float(tiltcap.caps(home)[0]) == pytest.approx(12.0)  # (the least of the bracketing nodes: all lifted at home)
    ceiling.apply("t12m8h12n6")  # idempotent
    with pytest.raises(AssertionError):
        ceiling.apply("t18m4h18")


def test_aim_and_depth_follow_need(monkeypatch):
    args = ([100.0, 0.0], [-1000.0, 0.0], 1500.0, 0.8, 0.0)
    assert coslide.aim_deg(*args) == pytest.approx(8.0)  # (a 30°+ aim, the table's 8°)
    monkeypatch.setattr(tiltcap, "NEED", 12.0)
    assert coslide.aim_deg(*args) == pytest.approx(12.0)
    assert coslide.aim_deg(*args, cap=5.0) == 5.0


class _Plant:
    """What Watch reads of a plant: the constraint types, the contacts (geom pairs, distances), geom names."""

    def __init__(self, efc, pairs, dist):
        self.d = SimpleNamespace(nefc=len(efc), efc_type=np.array(efc), ncon=len(pairs),
                                 contact=SimpleNamespace(geom=np.array(pairs, int).reshape(-1, 2), dist=np.array(dist, float)))
        self.m = SimpleNamespace(geom=lambda i: SimpleNamespace(name=str(i), id=99 if i == "ball" else i))  # (the ball is geom 99)
        self.ball = True


def test_watch_counts_machine_contacts_and_limits_not_the_balls():
    w = ceiling.Watch()
    lim, other = mujoco.mjtConstraint.mjCNSTR_LIMIT_JOINT, mujoco.mjtConstraint.mjCNSTR_CONTACT_FRICTIONLESS
    w(_Plant([other], [], []), None, 0.0)
    w(_Plant([lim, other], [(1, 99), (4, 5), (2, 3)], [-0.1, 0.2, -0.05]), None, 0.0)  # a limit; the ball's contact, an apart pair, a penetrating pair
    assert w.lim == 1 and w.con == 1
    r = w.result()
    assert r["ceil_lim"] == 1 and r["ceil_con"] == 1 and r["ceil_pairs"] == {"2|3": 1}
