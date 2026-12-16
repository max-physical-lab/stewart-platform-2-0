"""Joint limits from geometry.

Each joint is swept alone (CAD state, the distal side turned by q) and
checked for contact outside its bearing zone between the two bodies it
links: the free interval around the CAD angle is that joint's mechanical
range, and the parts that close it are recorded. Adjacent bodies move
relative to each other only through their joint, so at any pose the range
check replaces their mesh test exactly (up to TOL).

Partners (space/pairs.py) are the other pairs one joint alone moves: a crank
against any static part (A), a fork against the plate or any mount (R3).
They are swept in the bolted zero assembly — the moving body turned about
its joint, its anchor at zero — with the clearance margin, as the meshes
would judge them; their ranges stand in for those pairs' mesh tests.

Signatures (leg_signature, partner_signature) hash space/jsjson.py's
stringify: its byte format is frozen, so the stored files' signatures hold.
"""

from __future__ import annotations

import math
import struct
from pathlib import Path

import numpy as np

from core.rig import zero_placement_of
from source.jitcache import fresh

from . import terms
from .terms import (
    SLACK_RULE,
    STEP,
    TOL,
)  # (space/terms.py: the sweep's constants, read by the judge without this module)
from .ik import njit
from .jsjson import fixed, stringify
from .legkin import compose, farthest, screw
from kin.crank import ZERO
from core.angle import DEG
from .pairs import decider
from .scene import mesh_key

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)


def fnv(s: str) -> str:
    """FNV-1a over UTF-16 code units, as the JS limits module fnv (hex, no padding)."""
    h = 2166136261
    data = s.encode("utf-16-le")
    for unit in struct.unpack(f"<{len(data) // 2}H", data):
        h = ((h ^ unit) * 16777619) & 0xFFFFFFFF
    return format(h, "x")


def _fixed(a, d: int = 6) -> list:
    """Number.prototype.toFixed(d) of each."""
    return [fixed(v, d) for v in np.ravel(np.asarray(a, float)).tolist()]


def leg_signature(rig: dict) -> str:
    """What the sweep depends on: each leg's joint axes and body membership."""
    return fnv(
        stringify(
            [
                [[_fixed([*j["point"], *j["dir"]]) for j in g["joints"]], [g["bodies"][b] for b in rig["bodies"]]]
                for g in rig["legs"]
            ]
        )
    )


def slacked(assets: Path | None = None) -> list:
    """[SLACK, the collision.npz key of `assets` (default: the built assets; scene.mesh_key), terms.SLACK_RULE] as signatures hash them;
    [] at 0 (the signature from before the slack, unchanged)."""
    return [terms.SLACK, mesh_key() if assets is None else mesh_key(assets), SLACK_RULE] if terms.SLACK else []


def partner_signature(rig: dict, catalog: dict, assets: Path | None = None) -> str:
    """The partner sweep also depends on the plate, the mounts' bolted placement,
    every collidable part (id, name, volume, centroid, bounding box) and the
    meshes' clearance slack (space/terms.py SLACK; the meshes of `assets`, default the built assets)."""
    shapes = [
        [e["id"], e["name"], fixed(e["volume"], 3), _fixed(e["centroid"]), _fixed(np.ravel(e["bbox"]))]
        for e in catalog["parts"]
        if e.get("collide") is not False
    ]
    p, home = rig["platform"], zero_placement_of(rig)
    return fnv(
        stringify(
            [
                leg_signature(rig),
                p["ids"],
                _fixed(p["center"]),
                *slacked(assets),
                _fixed([*np.ravel(home["R"]), *home["t"]]),
                [_fixed([*np.ravel(g["mount"]["R"]), *g["mount"]["t"]]) for g in rig["legs"]],
                shapes,
            ]
        )
    )


def partner_joints(rig: dict) -> list:
    return [0, len(rig["chain"]) - 1]


def partner_body(rig: dict, j: int) -> int:
    """The chain body a partner joint turns: the crank (A) or the fork (the last)."""
    last = len(rig["chain"]) - 1
    if j not in (0, last):
        raise ValueError(f"joint {rig['chain'][j]} has no partners")
    return 0 if j == 0 else last - 1


def swept_state(place, rig: dict, leg: int, j: int, q_deg: float):
    """CAD state with joint j of `leg` turned by q_deg (the distal side moves;
    the gearbox pulleys stay at the CAD angle, as the JS limits module has them)."""
    st = place.cad_state()
    J = rig["legs"][leg]["joints"][j]
    T = screw(np.array(J["point"], float), np.array(J["dir"], float), q_deg * DEG)
    for c in range(j + 1, len(rig["bodies"]) + 1):
        st.R[2 + 6 * leg + c - 1], st.t[2 + 6 * leg + c - 1] = T
    st.leg_q[leg][j] = q_deg * DEG
    return st


def partner_state(rig: dict, zero, leg: int, j: int, q_deg: float):
    """Zero assembly with joint j of `leg` at q_deg (absolute, as the IK's q):
    the crank turned about A, or the fork about R3 relative to its bolted mount."""
    J, last, body = rig["legs"][leg]["joints"][j], len(rig["chain"]) - 1, partner_body(rig, j)
    spin = screw(np.array(J["point"], float), np.array(J["dir"], float), (1 if j == 0 else -1) * q_deg * DEG)
    T = spin if j == 0 else compose(zero.leg_T(leg, last), spin)
    st = type(zero)(zero.R.copy(), zero.t.copy(), zero.leg_q.copy())
    st.R[2 + 6 * leg + body], st.t[2 + 6 * leg + body] = T
    st.leg_q[leg][j] = q_deg * DEG
    return st


def march(hit, q0: float, sign: int, step: float = STEP):
    """From q0 toward q0 ± 180 in `step`, the last free angle before the first
    hit (hit(q) -> {a, b} or None): {q, a, b}, or None if none."""
    ok, n = 0.0, round(180 / step)  # by index: a float sum can skip s = 180
    for i in range(1, n + 1):
        s = 180.0 if i == n else i * step
        h = hit(q0 + sign * s)
        if not h:
            ok = s
            continue
        lo, hi, culprit = ok, s, h
        while hi - lo > TOL:
            mid = (lo + hi) / 2
            m = hit(q0 + sign * mid)
            if m:
                hi, culprit = mid, m
            else:
                lo = mid
        return {"q": q0 + sign * lo, "a": culprit["a"], "b": culprit["b"]}
    return None


def sweep_limits(C, log=lambda leg, r: None, which=lambda leg, j: True) -> list:
    """table[leg][joint] = {joint, min, max} ({q, a, b} deg or None)."""
    rig, out = C.rig, []
    for leg in range(len(rig["legs"])):
        row = []
        for j, name in enumerate(rig["chain"]):
            if not which(leg, j):
                row.append(None)
                continue
            sub = C.subset(
                lambda A, B, kind, leg=leg, j=j: (
                    A["m"].leg == leg == B["m"].leg and sorted((A["m"].chain, B["m"].chain)) == [j, j + 1]
                )
            )
            hit = lambda q, leg=leg, j=j, sub=sub: (
                C.check(swept_state(C.placement, rig, leg, j, q), subset=sub)["collisions"] or [None]
            )[0]
            if hit(0):
                raise RuntimeError(f"leg {leg} joint {name} collides at its CAD angle")
            r = {"joint": name, "min": march(hit, 0.0, -1), "max": march(hit, 0.0, +1)}
            log(leg, r)
            row.append(r)
        out.append(row)
    return out


def sweep_partners(C, platform, margin: float, log=lambda leg, r: None, which=lambda leg, j: True) -> list:
    """partners[leg][joint] = {joint, center, min, max} (deg, absolute; the sweep
    spans center ± 180) for the joints that have partners, else None. The
    march steps so that no point of the turning body moves more than the
    margin: a contact cannot fall between two samples."""
    rig = C.rig
    r = platform.solve(ZERO)
    if not r.ok:
        raise RuntimeError("pose zero does not close every leg")
    zero, joints, out = C.placement.pose_state(r), partner_joints(rig), []
    for leg in range(len(rig["legs"])):
        row = []
        for j, name in enumerate(rig["chain"]):
            if j not in joints or not which(leg, j):
                row.append(None)
                continue
            sub = C.subset(
                lambda A, B, kind, leg=leg, j=j: (lambda d: bool(d and not d[2] and d[0] == leg and d[1] == j))(
                    decider(A["m"], B["m"], rig)
                )
            )

            def hit(q, sub=sub, j=j, leg=leg):
                rep = C.check(partner_state(rig, zero, leg, j, q), margin=margin, subset=sub)
                return (rep["collisions"] or rep["near"] or [None])[0]

            q0 = zero.leg_q[leg][j] / DEG
            if hit(q0):
                raise RuntimeError(
                    f"leg {leg} {name} partners are closer than {margin} mm at zero (+ each pair's slack on the meshes, ≤ {terms.SLACK:g})"
                )
            ids = set(rig["legs"][leg]["bodies"][rig["bodies"][partner_body(rig, j)]])
            J = rig["legs"][leg]["joints"][j]
            radius = farthest(
                np.concatenate([np.zeros((0, 3))] + [C.cad(p) for p in C.parts if p["id"] in ids]), J["point"], J["dir"]
            )  # the partners' farthest vertex from the joint's axis (CAD)
            step = 180 / math.ceil(180 / min(STEP, (margin / radius) / DEG))
            res = {"joint": name, "center": q0, "min": march(hit, q0, -1, step), "max": march(hit, q0, +1, step)}
            log(leg, res)
            row.append(res)
        out.append(row)
    return out


class Limits:
    """Range checker over joint_limits JSON ({signature, table, partners?}).
    The partner ranges are used only with the catalog to verify them against
    (a design variant moves the plate or the frame: it passes none, and those
    pairs stay on the meshes), and only at the margin they were swept with."""

    def __init__(self, data: dict, rig: dict, catalog: dict | None = None):
        if data["signature"] != leg_signature(rig):
            raise ValueError(
                "joint_limits.json was swept for different leg geometry: run `npm run space` (it sweeps the limits first)"
            )
        self.table, self.extra = data["table"], None
        if catalog is not None and data.get("partners"):
            if data["partners"]["signature"] != partner_signature(rig, catalog):
                raise ValueError(
                    "joint_limits.json partners were swept for another assembly: run `npm run space` (it sweeps the limits first)"
                )
            self.extra = data["partners"]["table"]
        self.partners = self.extra is not None
        self.margin = data["partners"]["margin"] if self.partners else None
        self._rows = _pack(self.table, self.extra)

    @staticmethod
    def _past(row, x, s):
        """The end of row's span (center ± 180) x (deg) is within s of or past, or None."""
        if not row:
            return None
        c = row.get("center") or 0
        d = c + math.fmod(math.fmod(x - c + 180, 360) + 360, 360) - 180  # JS's %, sign of the dividend
        if row["min"] and d < row["min"]["q"] + s:
            return row["min"]
        if row["max"] and d > row["max"]["q"] - s:
            return row["max"]
        return None

    def _clear(self, leg_q, partners, slack) -> bool:
        """Nothing for violations to find, by the compiled scan (_any)? False off
        the tables' shape or at a non-finite joint: violations' loop then decides."""
        q = np.ascontiguousarray(leg_q, float)
        sl = np.ascontiguousarray(slack, float) if slack is not None else q
        if q.shape != self._rows.shape[1:3] or sl.shape != q.shape or not np.isfinite(q).all():
            return False
        return not _any(q, sl, slack is not None, self._rows, bool(partners and self.extra))

    def first(self, leg_q, partners: bool = True, slack=None):
        """violations()[0], or None: the scan compiled (_clear), the stop built by violations."""
        return None if self._clear(leg_q, partners, slack) else next(iter(self._scan(leg_q, partners, slack)), None)

    def violations(self, leg_q, partners: bool = True, slack=None) -> list:
        """Every joint past its range (or its partners'), each range shrunk by
        slack[leg][joint] rad (the operational error) -> [{kind: 'joint', …}]."""
        return [] if self._clear(leg_q, partners, slack) else self._scan(leg_q, partners, slack)

    def _scan(self, leg_q, partners, slack) -> list:
        """violations' loop, joint by joint (_past)."""
        out = []
        for leg, q in enumerate(np.asarray(leg_q, float)):
            for j, x in enumerate(q):
                d, s = x / DEG, (slack[leg][j] / DEG if slack is not None else 0.0)
                row = self.table[leg][j]
                lim = self._past(row, d, s)
                if lim:
                    out.append(
                        {
                            "kind": "joint",
                            "leg": leg,
                            "joint": row["joint"],
                            "qDeg": d,
                            "limitDeg": lim["q"],
                            "slackDeg": s,
                            "a": lim["a"],
                            "b": lim["b"],
                        }
                    )
                far = partners and self.extra and self._past(self.extra[leg][j], d, s)
                if far:
                    out.append(
                        {
                            "kind": "joint",
                            "partner": True,
                            "leg": leg,
                            "joint": row["joint"],
                            "qDeg": d,
                            "limitDeg": far["q"],
                            "slackDeg": s,
                            "a": far["a"],
                            "b": far["b"],
                        }
                    )
        return out


def _pack(table, extra) -> np.ndarray:
    """The tables as arrays for _any: (table, partners) × leg × joint × [row, center, has min, min, has max, max]."""
    out = np.zeros((2, len(table), max(map(len, table)), 6))
    for kind, tab in enumerate((table, extra)):
        for leg, rows in enumerate(tab or []):
            for j, row in enumerate(rows):
                if row:
                    out[kind, leg, j, :2] = 1, row.get("center") or 0
                    if row["min"]:
                        out[kind, leg, j, 2:4] = 1, row["min"]["q"]
                    if row["max"]:
                        out[kind, leg, j, 4:] = 1, row["max"]["q"]
    return out


@njit()
def _any(q, slack, slacked, rows, partners) -> bool:
    """Whether Limits.violations finds anything (its _past, the same arithmetic)."""
    for leg in range(q.shape[0]):
        for j in range(q.shape[1]):
            x = q[leg, j] / DEG
            s = slack[leg, j] / DEG if slacked else 0.0
            for kind in range(2 if partners else 1):
                r = rows[kind, leg, j]
                if r[0] == 0:
                    continue
                d = r[1] + np.fmod(np.fmod(x - r[1] + 180, 360) + 360, 360) - 180  # fmod is exact: math.fmod's
                if (r[2] != 0 and d < r[3] + s) or (r[4] != 0 and d > r[5] - s):
                    return True
    return False
