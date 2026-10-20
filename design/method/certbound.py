"""The certificate's bound of one design (certify.py has the points, decide.py
and funnel.py stage 3 use it).

Bound of a design D (one β) at the certify level, after any subset R of its
certify rays has run:
  Q_C(D) <= B(D) = min(Kt(P)/Kt_b, Kr(P)/Kr_b) · (s̄/s_min,b)²
  P   poses known to be among D's certify reach poses: home; both poses of
      every ray of R; of every screen ray of D the certify level reproduces
      (unrefined: the same at every refine, rays.py); and of every other
      screen ray with s_S >= 1 (its certify s is >= s_S, and the reach
      poses clamp s at 1: poses.py reach_poses)
  s̄   min over D's certify rays of: s (R and the reproduced rays: exact);
      the other screen rays' max(hi, s_S) (the certify bisection continues
      the screen's halvings below hi; an empty one, s_S > hi, gives s_S at
      every refine: rays.py; walk rays: s_S + STEP/2^refine_S); the
      IK-only stop + TOL (root method); S_MAX
Proof: Kt_C, Kr_C are minima over D's certify reach poses and P is a subset
(a pose's stiffness does not depend on the other poses: design/fullmodel.py
stiffness_each); each term of s̄ is >= its ray's certify s (rays.py); Q_C
and B are the same arithmetic of these, and IEEE rounding keeps the order of
min, /, · and ² on positive numbers, so the bound is exact. The only premise
is the code's determinism, given the screen's seed, method and verify and a
refine at least the screen's (spec.py enforces them), with a design's checks
(the violation at each sampled pose, the IK root) the same at both levels.
Every cache entry is of one geometry: the evaluator builds the design its
key names (evaluator.py key_design), whichever design sharing the key asked
first.

Ray order: rays run in the order learned from every fully run certify design
(the baseline first): the directions that held the lowest s/s_min and the
lowest j/J of a design, interleaved (j: a ray's poses' stiffness ratio).
"""

from __future__ import annotations

import asyncio
import math

from space.jsjson import fixed, number

from .rayconst import S_MAX, STEP, TOL

INF = math.inf
HOME = [0, 0, 0, 0, 0, 0]


def r9(d) -> str:
    """A direction's key: 9 decimals (JS +x.toFixed(9), joined)."""
    return ",".join(number(float(fixed(x, 9))) for x in d)


def is_fault(ray) -> bool:
    return bool(ray and ray.get("stop") and ray["stop"].get("cls") == "design")


class _State:
    """Bound state of one design at the certify level."""

    def __init__(self, design, n: int):
        self.design = design
        self.s: list[float | None] = [None] * n
        self.j: list[float | None] = [None] * n
        self.cap = [S_MAX + 1e-9] * n  # S_MAX (+1e-9: the walk's summed 0.1 steps can end a hair above it)
        self.t = self.r = INF
        self.done, self.fault = 0, False
        self.dead: str | None = None


class Point:  # certify.py
    cur: _State | None
    nxt: _State | None
    proof: str | None
    Q: float | None
    result: dict | None

    def __init__(self, id_, at, K: int, certify, k0: int):
        self.id, self.at, self.K, self.certify, self.k0, self.k = id_, at, K, certify, k0, k0
        self.cur = self.nxt = self.proof = self.Q = self.result = None
        self.history, self.shifts, self.rays, self.stalled = [], [], 0, False


class Bounds:
    """The designs' bounds and the learned ray order; certify.py Certifier adds the points."""

    def __init__(self, ev, spec: dict, base: dict, log=lambda _e: None):
        lv = ev.levels["certify"]
        self.ev, self.spec, self.base, self.log = ev, spec, base, log
        self.n, self.half, self.tie = len(lv["dirs"]), spec["task"]["half"], spec["decision"]["tie"]
        self.root = lv["method"] == "root"
        self.ds = (STEP / 2 ** spec["fidelity"]["screen"]["refine"]) * (1 + 1e-9)
        self.c_index = {r9(d): i for i, d in enumerate(lv["dirs"])}
        self.step = max(1, getattr(ev, "workers", 1) or 1)
        self.HS, self.HJ = [INF] * self.n, [INF] * self.n
        self.order = list(range(self.n))
        self.points: dict = {}
        self._best = -INF

    def j_of(self, st) -> float:
        b = self.base["stiff"]
        return min(st["stiffT"] / b["stiffT"], st["stiffR"] / b["stiffR"]) if st else INF

    def poses_of(self, ray, s=None):
        s = ray["s"] if s is None else s
        return [[v * t * min(s, 1) * self.half[k] for k, v in enumerate(ray["dir"])] for t in (0.5, 1)]

    def learn(self, s, j):
        """Ray order from a fully run design: per direction its lowest s/s_min and j/J."""
        sm, jm = min(s), min(j)
        for i in range(self.n):
            self.HS[i] = min(self.HS[i], s[i] / sm)
            self.HJ[i] = min(self.HJ[i], j[i] / jm)
        by_s = sorted(self.order, key=lambda a: (self.HS[a], a))
        by_j = sorted(self.order, key=lambda a: (self.HJ[a], a))
        seen, self.order = set(), []
        for m in range(self.n):
            for i in (by_s[m], by_j[m]):
                if i not in seen:
                    seen.add(i)
                    self.order.append(i)

    async def design(self, d) -> _State:
        st = _State(d, self.n)
        h = await self.ev.home(d)
        if h.get("infeasible") or h["home"].get("violation"):  # invalid (boundary.py)
            st.dead, st.fault = ("infeasible" if h.get("infeasible") else "home"), True
            return st
        ik, cert, scr, home = await asyncio.gather(
            self.ev.ik(d, "certify") if self.root else _none(), self.ev.peek(d, "certify"),
            self.ev.peek(d, "screen"), self.ev.stiff_each(d, [HOME]))
        self.absorb_stiff(st, home)
        if ik:
            for i, x in enumerate(ik):
                st.cap[i] = min(st.cap[i], x["s"] + TOL)
        extra = []
        for ray in scr:
            i = self.c_index.get(r9(ray["dir"])) if ray else None
            if i is None or cert[i]:
                continue
            st.cap[i] = min(st.cap[i], self.cap_of(ray))
            if ray["s"] >= 1:
                extra += self.poses_of(ray, 1)
        if extra:
            self.absorb_stiff(st, await self.ev.stiff_each(d, extra))
        await self.absorb(st, [i for i, ray in enumerate(cert) if ray], cert)
        return st

    def cap_of(self, ray) -> float:
        """A screen ray's certify s is at most this."""
        if not self.root:
            return ray["s"] + self.ds
        if ray.get("refined") is False:
            raise RuntimeError(f"certify: unrefined screen ray not reused (dir {ray['dir']}): level settings differ?")
        if "hi" not in ray:
            raise RuntimeError(f"certify: refined root screen ray without hi (dir {ray['dir']})")
        return max(ray["hi"], ray["s"])

    @staticmethod
    def absorb_stiff(st, each):
        for x in each or []:
            if x:
                st.t, st.r = min(st.t, x["stiffT"]), min(st.r, x["stiffR"])

    async def absorb(self, st, idx, rays):
        if not idx:
            return
        each = await self.ev.stiff_each(st.design, [p for i in idx for p in self.poses_of(rays[i])])
        for m, i in enumerate(idx):
            st.s[i] = rays[i]["s"]
            st.done += 1
            st.fault = st.fault or is_fault(rays[i])
            st.j[i] = min(self.j_of(each[2 * m]), self.j_of(each[2 * m + 1]))
        self.absorb_stiff(st, each)

    def bound(self, st) -> float:
        if not st or st.fault:
            return -INF  # none or invalid: not the boundary
        s = min((st.s[i] if st.s[i] is not None else st.cap[i]) for i in range(self.n)) if self.n else INF
        b = self.base["stiff"]
        return min(st.t / b["stiffT"], st.r / b["stiffR"]) * (s / self.base["sMin"]) ** 2

    async def advance(self, st, size: int) -> int:
        idx = [i for i in self.order if st.s[i] is None][:size]
        rays = await self.ev.rays(st.design, "certify", idx)
        await self.absorb(st, idx, rays)
        if st.done == self.n and not st.fault:
            self.learn(st.s, st.j)
        return len(idx)

    async def init(self):
        """Baseline profile: the first ray order."""
        cov = await self.ev.coverage(self.base["design"], "certify")
        each = await self.ev.stiff_each(self.base["design"], [p for r in cov["rays"] for p in self.poses_of(r)])
        self.learn([r["s"] for r in cov["rays"]],
                   [min(self.j_of(each[2 * i]), self.j_of(each[2 * i + 1])) for i in range(len(cov["rays"]))])


async def _none():
    return None
