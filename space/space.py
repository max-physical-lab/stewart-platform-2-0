"""The motion space: every pose the platform can take,
reached continuously from zero (pose 0).
  feasible = the kinematic constraints (space/stops.py)
           ∧ no part contact outside a joint's bearing zone
           ∧ clearance ≥ margin between parts that do not touch by design
checked cheap first: IK and joint tables (µs), then the meshes (probe, ms).
A Platform carries the IK branch, so every query walks from its pose.

walk(P, to): from P's pose along the straight line, to the first violation.
The kinematic root comes first (a march, then bisection: those constraints
are smooth); the meshes then verify the stretch below it in steps where no
part moves more than `step` mm between samples (its bounding sphere:
|Δc| + r·angle). At step = margin/2 two parts close in by at most the margin
per step: between two samples where they clear the margin they keep at
least margin/2 — no contact between parts held to the clearance can fall
between samples. Parts that only must not touch (one leg's own) would have
to cross a wall thinner than 2·step. The first violation is bisected to TOL.
slice(P, axis, sign): the connected feasible interval along one pose axis.
Both are generators; one dropped before it finishes leaves P where it was.
meshes: True (the mesh test), FAST (the meshes by their bounds alone,
space/probe.py: a pose it passes the mesh test passes) or False (the
kinematic side only).
"""

from __future__ import annotations

import weakref
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import numpy as np

from source.closure import code_fingerprint, imports

from . import limits as tables  # the module (Space takes a Limits named limits)
from .terms import CLEAR, FAST, run
from .terms import WALK_TOL as TOL
from .jsjson import stringify
from .legkin import rot_dist
from .stops import kinematic
from .limits import fnv, partner_signature
from .need import finish
from .tracked_platform import Platform
from .project import walk as fast_walk

if TYPE_CHECKING:
    from .probe import Probe  # the collision library's probe: loaded by Space.__init__ only with a CAD collider

KIN = np.array([2, 2, 2, 1, 1, 1], float)  # mm, deg: kinematic march
BACKOFF = np.full(6, 0.01)  # kept inside a reach / branch root
SCAN = 4.0  # mm: a slice's first mesh pass (finds what stops it; a thinner violation can slip through)


Meshes = bool | Literal["fast"]
SEARCH = 15  # changes to what the search finds from the same inputs (bump it with any such change: CLAUDE.md)


@cache
def search_code() -> str:
    """A hash of the repo files the motion space's search imports (space/pipeline.py's closure, the one the PIN test takes), by syntax
    tree: a comment or docstring edit leaves it, a change to what the code does moves it (source/closure.py code_fingerprint). It keys the
    shared product cache (space/__main__.py, source/kept.py), so an entry is never reused across code. It is not in the judge
    (space_signature): a code change keeps a stored search, and the behavioral pin (tests/test_space_search.py PIN_OUTPUT, #832) fails
    instead when the search's output moves."""
    return code_fingerprint(sorted(imports(["space/pipeline.py"])))


def space_signature(rig, catalog, limits_file, margin: float = CLEAR, err=None, assets: Path | None = None) -> str:
    """What a motion space was computed for (motion_space JSON): the assembly,
    the joint and partner tables, the clearance and the meshes' slack on it, the
    operational error, and by
    which search (SEARCH: an older search's file is refused). `assets`: the directory whose collision.npz key is the meshes'
    (default: the built assets)."""
    return fnv(
        stringify(
            [
                partner_signature(rig, catalog, assets),
                limits_file["table"],
                limits_file["partners"],
                margin,
                err,
                *tables.slacked(assets),
                SEARCH,
            ]
        )
    )


class Space:
    def __init__(
        self, rig, collider=None, limits=None, margin: float = CLEAR, step=None, err=None, prober: Probe | None = None
    ):
        if err and limits is None:
            raise ValueError("Space: the operational error needs the joint tables (limits)")
        self.rig, self.collider, self.limits, self.margin, self.err = rig, collider, limits, margin, err
        self.step = margin / 2 if step is None else step
        self.partners = bool(limits is not None and limits.partners and limits.margin == margin)
        self.prober: Probe | None = None
        if collider is not None:  # every moving part's bounding sphere (CAD)
            from .probe import Probe  # lazy: the collision side (a kinematic Space never loads it)

            prober = self.prober = prober or Probe.of(collider)
            moving = np.array([p["m"].group != "static" for p in collider.parts])
            self._slot = collider.slot[moving]
            self._c, self._r = prober.c_whole[moving], prober.r_whole[moving]
        self._cleared = weakref.WeakKeyDictionary()  # P -> (its last state cleared, by which test: True or FAST)
        self._ladder: list | None = None  # sp and its twins at error balls e·2^j (space/project.py ladder)

    def platform(self) -> Platform:
        return Platform(self.rig)

    def lane(self) -> Space:
        """This space for a thread of its own: the same rig, collider, tables and error, a probe of its own memory and scratch
        (space/probe.py Probe.lane). Queries on one lane are one thread's at a time (the caller's lock); two lanes' run at once."""
        from .probe import Probe  # lazy: the collision side

        assert self.collider is not None
        return Space(
            self.rig,
            self.collider,
            self.limits,
            self.margin,
            self.step,
            self.err,
            prober=Probe.of(self.collider).lane(),
        )

    def clone(self, err=None, *, e=None) -> Space:
        """This space with another operational error: the same rig, collider, limits, margin, step and prober.
        `e` (mm, deg's rho kept from this space's err) or the whole err dict (space/project.py ladder's twins)."""
        if e is not None:
            if err is not None:
                raise ValueError("Space.clone: give e or err, not both")
            err = {"e": e, "rho": self.err["rho"]}  # pyright: ignore[reportOptionalSubscript]  # clone(e=) is only asked of a space carrying err (the ladder's twins)
        return Space(
            self.rig,
            self.collider,
            self.limits,
            self.margin,
            self.step,
            self.err if err is None else err,
            prober=self.prober,
        )

    def moved(self, st0, st1) -> float:
        """Most any part moves from one placement state to another (mm, a bound)."""
        A, B = (st0.R[self._slot], st0.t[self._slot]), (st1.R[self._slot], st1.t[self._slot])
        d = np.einsum("pij,pj->pi", B[0] - A[0], self._c) + B[1] - A[1]
        return float((np.linalg.norm(d, axis=1) + self._r * rot_dist(B[0], A[0])).max())

    def _mark(self, P, meshes: Meshes):
        self._cleared[P] = (P.save(), meshes)

    def _known(self, P, meshes: Meshes) -> bool:
        """P's state cleared by this test or a stricter one (FAST passes imply the mesh test's)."""
        s = self._cleared.get(P)
        now = P.save()
        return (
            s is not None
            and (s[1] == FAST or meshes is True)
            and np.array_equal(s[0][1], now[1])
            and np.array_equal(s[0][0], now[0])
        )

    def _probe(self, k, meshes: Meshes = True):
        err = {n: k[n] for n in ("dq", "ball", "ratio", "rigid")} if k.get("dq") is not None else None
        assert self.prober is not None
        return self.prober.probe(k["st"], self.margin, self.limits, err, later=True, fast=meshes == FAST)

    def check(self, P, pose, meshes: Meshes = True) -> dict:
        """P to `pose` if feasible -> {stop: None, st, r, dq, ball}; else {stop}
        and P stays. meshes False: the kinematic side only."""
        out = self._check(P, pose, meshes)
        finish(out["stop"])
        return out

    def _check(self, P, pose, meshes: Meshes = True) -> dict:  # a stop's need left to finish (space/probe.py)
        saved = P.save()
        k = kinematic(P, pose, self.limits, self.partners, self.err)
        if k["stop"]:
            return {"stop": k["stop"]}
        k["st"] = (
            self.collider.placement.pose_state(k["r"]) if self.collider is not None else None
        )  # kinematic space: none
        if meshes and self.collider is not None:
            v = self._probe(k, meshes)
            if v:
                P.restore(saved)
                return {"stop": v}
            self._mark(P, meshes)
        return k

    def walk(self, P, to, step=None, meshes: Meshes = True):
        """A generator (yields u after each mesh probe) -> {pose, u, stop}: the
        last feasible pose on the line from P's pose to `to` and what stops it
        there (None: reached). P ends at that pose; dropped early, P is back."""
        start, done = P.save(), False
        try:
            to = np.asarray(to, float)
            out = yield from (
                fast_walk(self, P, start, to, TOL)
                if meshes == FAST
                else self._walk(P, start, to, self.step if step is None else step, meshes)
            )
            finish(out["stop"])
            done = True
            return out
        finally:
            if not done:
                P.restore(start)

    def _walk(self, P, start, to, dmax, meshes: Meshes):
        if to.shape != (6,) or not np.isfinite(to).all():
            raise ValueError(f"walk to {to.tolist()}: want 6 finite coordinates")
        frm = P.last()
        d = to - frm
        at = lambda u: frm + u * d
        per = lambda lim: float(
            np.min(np.where(np.abs(d) > 1e-12, lim / np.where(np.abs(d) > 1e-12, np.abs(d), 1), np.inf))
        )
        tol_u = per(TOL)
        if tol_u == np.inf:
            return {"pose": frm, "u": 1.0, "stop": None}
        lo, hi, kstop, s_lo = 0.0, None, None, start  # 1. the kinematic root
        u = min(1.0, per(KIN))
        while True:
            c = self._check(P, at(u), meshes=False)
            if c["stop"]:
                hi, kstop = u, c["stop"]
                break
            lo, s_lo = u, P.save()
            if u >= 1:
                break
            u = min(1.0, u + per(KIN))
        if hi is not None:
            while hi - lo > tol_u:
                mid = (lo + hi) / 2
                P.restore(s_lo)
                c = self._check(P, at(mid), meshes=False)
                if c["stop"]:
                    hi, kstop = mid, c["stop"]
                else:
                    lo, s_lo = mid, P.save()
            assert kstop is not None
            if kstop["type"] in ("reach", "branch"):
                back = max(0.0, lo - per(BACKOFF))
                P.restore(s_lo)  # a short step back from the last solved state
                if back > 0 and self._check(P, at(back), meshes=False)["stop"]:
                    raise RuntimeError(
                        f"walk: {at(back).tolist()} does not solve a backoff away from {at(lo).tolist()}"
                    )
                lo, s_lo = back, P.save()
        end = lo
        if not meshes or self.collider is None:
            P.restore(s_lo if end > 0 else start)
            return {"pose": at(end), "u": end, "stop": kstop}
        P.restore(start)  # 2. the meshes below it
        if self._known(P, meshes):
            first = {"stop": None, "st": self.collider.placement.pose_state(P.solve(frm))}
        else:
            first = self._check(P, frm, meshes)
        if first["stop"]:
            return {"pose": frm, "u": 0.0, "stop": first["stop"]}
        u, st0, s0, h = 0.0, first["st"], P.save(), end

        def bisect(a, b, s_a, stop):
            while b - a > tol_u:
                mid = (a + b) / 2
                P.restore(s_a)
                c = self._check(P, at(mid), meshes)
                yield mid
                if c["stop"]:
                    b, stop = mid, c["stop"]
                else:
                    a, s_a = mid, P.save()
            P.restore(s_a)
            self._mark(P, meshes)
            return {"pose": at(a), "u": a, "stop": stop}

        while u < end:
            u1 = min(end, u + h)
            k = self._check(P, at(u1), meshes=False)
            if k["stop"]:  # between kinematic samples
                P.restore(s0)
                return (yield from bisect(u, u1, s0, k["stop"]))
            m = self.moved(st0, k["st"])
            if m > dmax:
                P.restore(s0)
                if u1 - u > tol_u:
                    h = (u1 - u) * max(0.1, 0.9 * dmax / m)
                    continue
                self._mark(P, meshes)  # a step under TOL moves a part more than `step`: the edge of a singularity
                return {"pose": at(u), "u": u, "stop": {"type": "singular", "moved": m}}
            v = self._probe(k, meshes)
            yield u1
            if v:
                P.restore(s0)
                return (yield from bisect(u, u1, s0, v))
            h = (u1 - u) * min(2.0, 0.9 * dmax / max(m, 1e-9))
            u, st0, s0 = u1, k["st"], P.save()
        self._mark(P, meshes)
        return {"pose": at(end), "u": end, "stop": kstop}

    def path(self, P, poses, meshes: Meshes = True):
        """The polyline from P's pose through `poses`, walked segment by
        segment (a generator; meshes as walk's) -> {pose, index, u, stop}: the
        last feasible pose, on segment `index` at u of its way. P ends at that pose."""
        poses = np.asarray(poses, float)
        if not len(poses):
            raise ValueError("path: no poses")
        last, index = {"pose": P.last(), "u": 0.0, "stop": None}, 0
        while index < len(poses):
            last = yield from self.walk(P, poses[index], meshes=meshes)
            if last["stop"]:
                break
            index += 1
        return {"pose": last["pose"], "index": min(index, len(poses) - 1), "u": last["u"], "stop": last["stop"]}

    def slice(self, P, axis: int, sign: int, reach: float = 50.0):
        """The connected feasible interval along `axis` from P's pose toward
        sign (±1), in three passes: kinematic, scan (SCAN mm part steps),
        certify (`step`). Yields {pass, value, stop} at each pass's end and
        {pass, at} as the meshes go. P is left where it was."""
        s0, frm = P.save(), P.last()
        try:

            def toward(dist):
                p = frm.copy()
                p[axis] += sign * dist
                return p

            dist = max(reach, 1.0)
            while True:
                kin = run(self.walk(P, toward(dist), meshes=False))
                P.restore(s0)
                if kin["stop"] or dist > 1e4:
                    break
                dist *= 2
            yield {"pass": "kinematic", "value": float(kin["pose"][axis]), "stop": kin["stop"]}
            if self.collider is None:
                return
            last = {"value": float(kin["pose"][axis]), "stop": kin["stop"]}
            for name, dmax in (("scan", SCAN), ("certify", self.step)):
                aim = kin["pose"].copy()
                aim[axis] = last["value"]
                g = self.walk(P, aim, step=dmax)
                try:
                    while True:
                        u = next(g)
                        yield {"pass": name, "at": frm[axis] + u * (last["value"] - frm[axis])}
                except StopIteration as e:
                    r = e.value
                P.restore(s0)
                last = {"value": float(r["pose"][axis]), "stop": r["stop"] or last["stop"]}
                yield {"pass": name, **last}
        finally:
            P.restore(s0)

    def segment(self, P, to, step=None, meshes: Meshes = True) -> dict:
        return run(self.walk(P, to, step, meshes))

    def certify(self, P, poses, meshes: Meshes = True) -> dict:
        return run(self.path(P, poses, meshes))
