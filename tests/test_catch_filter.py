"""rl/catchfilter.py: the live Catch behind the shield and the drives' feasibility filter keeps the F5 crank speed at the host's real tick
intervals (a late tick then its catch-up 0.1 ms behind it is 8× the speed of a fixed-step setpoint: catching/trial.py limits reads rpm per tick pair)."""

import json

import numpy as np

from balance.camera import Camera
from host.machine import RPM_MAX
from rl import law as L
from rl.catchfilter import FilteredCatch, violates
from rl.catchplan import build


class Bang(FilteredCatch):
    """The planner's pose plus a square wave in x, z and pitch: the filter has to move it."""

    def want(self, p, t, host):
        q = p.copy()
        q[0] += 30.0 * (int(t / 0.047) % 2) - 15.0
        q[2] += 12.0 * (int(t / 0.031) % 2)
        q[4] += 5.0 * (int(t / 0.053) % 2)
        return q


def test_the_filtered_setpoint_holds_the_crank_speed_at_jittered_ticks():
    rig = json.loads((L.ASSETS / "rig.json").read_text())
    catch, host = build("golf", rig, Camera(rig).plate_top, kind=Bang)
    rng = np.random.default_rng(0)
    t, q, rows = -0.5, host.q.copy(), []
    for dt in rng.choice([1.25e-3, 1.25e-3, 1.25e-3, 2.4e-3, 1e-4, 6e-4], 1600):  # a late tick then its catch-up, as the plant's clocks draw
        t += dt
        host.t = t
        pose = np.asarray(catch.pose(t, host), float)
        host.setpoint = pose.copy()
        host._keep(t)
        assert not violates(pose, catch.shield)
        q, ok = host.ik.reach(pose, q)
        assert ok.all()
        rows.append((t, q.copy()))
    ts, Q = np.array([r[0] for r in rows]), np.array([r[1] for r in rows])
    rpm = (np.abs(np.diff(Q, axis=0)) / np.diff(ts)[:, None]).max() * rig["gearbox"]["ratio"] * 60 / (2 * np.pi)
    assert catch.stats["rl_slew_ticks"] > 200  # (the filter worked)
    assert rpm <= RPM_MAX, f"{rpm:.0f} rpm past the F5 cap {RPM_MAX}"
