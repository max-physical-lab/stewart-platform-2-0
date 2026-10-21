"""Whether two parts the exact-mesh collider finds through each other are held apart by the model
(balance/contacts.py's verdict on a walked run): MuJoCo collides their covering proxies (`collidable`:
MuJoCo's own filter, re-derived) and those are in contact (`held`)."""

from __future__ import annotations

import mujoco
import numpy as np

from twin.proxies import covering, pieces

from .plant import MM

FAR_MM = 5.0  # mj_geomDistance's cutoff: farther proxies read as this far


def collidable(m, a: int, b: int) -> bool:
    """Whether MuJoCo makes contacts between geoms a and b: a declared pair, or the dynamic ones (contype
    against conaffinity, not one weld, not parent and child (but the world), not an excluded body pair)."""
    if any({int(m.pair_geom1[p]), int(m.pair_geom2[p])} == {a, b} for p in range(m.npair)):
        return True
    ba, bb = int(m.geom_bodyid[a]), int(m.geom_bodyid[b])
    if not (m.geom_contype[a] & m.geom_conaffinity[b] or m.geom_contype[b] & m.geom_conaffinity[a]):
        return False
    if m.body_weldid[ba] == m.body_weldid[bb]:
        return False
    if not m.opt.disableflags & mujoco.mjtDisableBit.mjDSBL_FILTERPARENT and \
            ((m.body_parentid[ba] == bb and bb != 0) or (m.body_parentid[bb] == ba and ba != 0)):
        return False
    lo, hi = min(m.body_weldid[ba], m.body_weldid[bb]), max(m.body_weldid[ba], m.body_weldid[bb])
    return (int(lo) << 16) + int(hi) not in set(m.exclude_signature.tolist())


def held(m, d, qpos, pa: str, pb: str) -> float | None:
    """mm between two proxies (in pieces: their closest pair the model collides) at this state, < 0 where
    they overlap; None: the model collides none of their pieces."""
    names = [m.geom(i).name for i in range(m.ngeom)]
    d.qpos[:] = qpos
    mujoco.mj_kinematics(m, d)
    far, fr = FAR_MM * MM, np.zeros(6)
    gaps = [mujoco.mj_geomDistance(m, d, ga, gb, far, fr) / MM for a in pieces(pa, names) for b in pieces(pb, names)
            if collidable(m, ga := m.geom(a).id, gb := m.geom(b).id)]
    return min(gaps) if gaps else None


def judge(name, f, run, m, d, body, limited, bad: list, missing: dict) -> float:
    """One walked run's refusals into `bad` (through each other: proxies apart or never colliding; still
    in at rest) and `missing` (no proxy covers a part): a joint past its table raises. -> the proxies'
    deepest give (mm)."""
    give = 0.0
    for k, (r, qpos, t) in enumerate(zip(run, f["qpos"], f["t"])):
        for h in r["hits"]:
            if h["kind"] == "joint" and h["joint"] not in limited:  # the walk ends here
                raise RuntimeError(f"{name}: {h['joint']}{h['leg']} past its table, {h['qDeg']:.1f}° ({h['a']} × {h['b']})")
            if h["kind"] == "joint" or h["d"] > 0 or body[h["a"]] == body[h["b"]]:
                continue  # a joint the model limits; apart; one rigid MJCF body
            pa, pb = covering(h["a"]), covering(h["b"])
            if not (pa and pb):
                missing.setdefault((h["a"], h["b"]), f"{name}, t {t:.2f} s")
                continue
            gap = held(m, d, qpos, pa, pb)
            if gap is None or gap > 0:
                bad.append(f"{name}, t {t:.2f} s: {h['a']} × {h['b']} through each other, their proxies "
                           + ("never collide" if gap is None else f"{gap:.2f} mm apart"))
                continue
            give = min(give, gap)
            if k == len(f["t"]) - 1 and f["rest"]:
                bad.append(f"{name}: {h['a']} × {h['b']} still through each other at rest (proxies {-gap:.2f} mm in)")
    return -give
