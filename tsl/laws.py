"""LAB (never merged). The law of main and of tilt-speed on one rig and ball, fed the same estimates."""
import json, math, sys
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tsl")]
import feasible_old
from control.balancer import Balancer, ControlSpec
from control.reference import path
from core.units import G_MM
from host.safety.accel import A_PLAN, V_BALANCE
from hw.ball import BALLS
from kin.crank import CrankIK
from kin.tilt import TiltCone

DOC = json.loads((ROOT / "rtcore/testdata/balance_stream.json").read_text())
RIGS = {"tennis": (94.925, 21.2), "golf": (72.8704, 23.61), "pingpong": (76.07022217395388, 23.22)}  # pivot mm, cap deg (motion_space.json)
DEG = math.pi / 180


def ik_doc(doc=DOC):
    legs = []
    for g in doc["legs"]:
        low = np.array(g["pivot"]) + g["c"] * np.array(g["e1"])
        up = low + [g["rod"], 0, 0]
        legs.append({"joints": [{"point": g["pivot"], "dir": g["w"]}], "lower": low, "upper": up, "mount": {"R": np.eye(3), "t": np.array(g["upper"]) - up}})
    return CrankIK({"platform": {"center": doc["center"]}, "legs": legs})


def base_of(ball, level=(0.0, 0.0)):
    """(the pose a balance is about, the tilt left to its law), as host/session/modectx.py makes them."""
    z, cap = RIGS[ball]
    cone = TiltCone((*DOC["home"], 0.0, 0.0, 0.0), np.array([0.0, 0.0, z]), cap)
    pose = np.array([0.0, 0.0, 0.0, *level, 0.0])
    return cone, cone.place(np.asarray(cone.home) + pose), cone.room(pose)


def law_of(which, ball, base, cap, ik, spec=ControlSpec(plan=0.0), lag=0.015):
    z = RIGS[ball][0]
    law = Balancer(BALLS[ball].k, [0, 0, z], cap, spec, lag=lag)
    if which == "new":
        law.bound(ik, base, A_PLAN, V_BALANCE)
    elif which == "ag":  # the new law on the budget the daemon's filter plans under (tag_grid.rs A_G)
        law.bound(ik, base, 4398.2, V_BALANCE)
    elif which == "wild":  # no limit worth the name: what stands between a law gone wrong and the cranks is the engine alone
        law.bound(ik, base, A_PLAN, V_BALANCE)
        w = 6 * float(law.limits.rate[0])
        law.shape(250.0, w)
        law.limits = None
    else:
        lim = feasible_old.crank_limits(ik, base, law.c, law.k, cap, 0.04, A_PLAN, 937.5)
        law.shape(lim.omega, lim.w_cap)
        law.limits = lim
    return law


# the law's ticks: the host's loop asks at 200 Hz and gets 5 ms and its own work
P = 0.0055


def ticks(name, rng, n):
    if name == "regular":
        return np.full(n, P)
    if name == "8ms":
        return np.full(n, 1 / 120)
    if name == "late1-4":  # one tick in ten late by 1..4 periods
        d = np.full(n, P)
        for i in range(9, n, 10):
            d[i] = P * (1 + rng.integers(1, 5))
        return d
    if name == "uneven":
        return rng.uniform(0.005, 0.012, n)
    if name == "gaps":  # a target now and then outlives its TTL (50 ms)
        d = rng.uniform(0.005, 0.009, n)
        d[rng.random(n) < 0.02] = rng.uniform(0.03, 0.12)
        return d
    raise KeyError(name)


def est(vel, ok=True, bias=(0.0, 0.0), pos=(0.0, 0.0)):
    return {"ok": ok, "pos": np.asarray(pos, float), "vel": np.asarray(vel, float), "bias": np.asarray(bias, float)}


BIG = 1e5  # mm/s: a speed the law answers with all the tilt there is


def across(phi, half):
    e = np.array([math.cos(phi), math.sin(phi)])
    return lambda t, law, a: est(-BIG * (1 if int(t / half) % 2 == 0 else -1) * e)


def round_(hz, way):
    return lambda t, law, a: est(-BIG * np.array([math.cos(2 * math.pi * hz * t), way * math.sin(2 * math.pi * hz * t)]))


def jumps(rng, lose=False, lo=0.01, hi=0.15):
    s = {"until": -1.0, "v": np.zeros(2), "gone": -1.0, "b": np.zeros(2)}

    def f(t, law, a):
        if t >= s["until"]:
            s["until"] = t + rng.uniform(lo, hi)
            s["u"] = rng.uniform(0, 1.5) * law.a_cap * np.array([math.cos(p := rng.uniform(0, 2 * math.pi)), math.sin(p)])
            if lose and rng.random() < 0.3:
                s["gone"], s["b"] = t + rng.uniform(0.02, 0.3), rng.normal(0, 400, 2)
        return est(-s["u"] / law.K[1], ok=t >= s["gone"], bias=s["b"])

    return f


def noise(rng):
    s = {"frame": -1.0, "e": None}

    def f(t, law, a):
        if t >= s["frame"]:
            s["frame"] = t + 1 / 120
            far = rng.normal(size=2) * 120 if rng.random() < 0.05 else 0.0
            s["e"] = est(rng.normal(0, 150, 2), pos=rng.normal(0, 10, 2) + far)
        return s["e"]

    return f


class Play:
    """A ball that rolls on the plate (which follows the law by 2/135 s and 5 ms), its targets jumping, thrown, pushed or led round a path."""

    def __init__(self, rng, what):
        self.rng, self.what, self.p, self.v, self.a, self.va, self.t, self.next, self.on = rng, what, np.zeros(2), np.zeros(2), np.zeros(2), np.zeros(2), 0.0, 0.3, False
        self.bias = rng.normal(0, 150, 2)

    def __call__(self, t, law, a):
        n = max(1, round((t - self.t) / 5e-4))
        h = (t - self.t) / n
        for _ in range(n):
            self.va = self.va + (135.0**2 * (a - self.a) - 270.0 * self.va) * h
            self.a = self.a + self.va * h
            self.v = self.v + (self.a + self.bias) * h
            self.p = self.p + self.v * h
        self.t = t
        r = self.rng
        if t >= self.next:
            self.next = t + r.uniform(0.25, 0.8)
            if self.what == "targets":
                law.set_target(r.uniform(-70, 70, 2))
            elif self.what == "throws":
                th = r.uniform(0, 2 * math.pi)
                law.throw(r.uniform(-40, 40, 2), 400 * np.array([math.cos(th), math.sin(th)]))
            elif self.what == "pushes":
                th = r.uniform(0, 2 * math.pi)
                self.v = self.v + 350 * np.array([math.cos(th), math.sin(th)])
            elif self.what == "path" and not self.on:
                self.on = True
                law.set_path(path("circle", 80.0, 1.45, 1.0, 5.0), t + 0.2)
        if math.hypot(*self.p) > 140:  # over the rail: put back
            self.p, self.v = np.zeros(2), np.zeros(2)
        return est(self.v + r.normal(0, 15, 2), pos=self.p + r.normal(0, 0.5, 2), bias=self.bias + r.normal(0, 40, 2))
