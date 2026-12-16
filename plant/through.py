"""Whether two parts the exact-mesh collider finds through each other are held apart by the model
(evals/contacts.py's verdict on a walked run): MuJoCo collides their covering proxies (`collidable`:
MuJoCo's own filter, re-derived) and those are in contact (`held`); and why every two the model does not
collide cannot meet (`apart`)."""

from __future__ import annotations

import re

import mujoco
import numpy as np

from space.pairs import Member, decider, rel_dof
from twin.proxies import covering, pieces

from plant.plant import MM

FAR_MM = 5.0  # mj_geomDistance's cutoff: farther proxies read as this far
# The contacts are soft (twin/proxies.py CONTACT): a press sinks proxies into each other, and the parts no deeper
# (each proxy contains its part). At most SINK_MM anywhere (the page's hand, 60 N: 1.6 mm), REST_MM at rest (the
# machine's own weight: 0.26 mm, leg 2's mount plate on its rod yoke clamp after a power cut at -30° pitch).
# SINK_MM has no derivation yet: it needs the per-pair proxy gap sequence of a contact sweep (SINK = 2 x q99.9 of it), and no sweep output exists.
SINK_MM, REST_MM = 2.0, 0.5


def collidable(m, a: int, b: int) -> bool:
    """Whether MuJoCo makes contacts between geoms a and b: a declared pair, or the dynamic ones — MuJoCo's own
    filter (the engine's collision driver (C)): not one weld, not parent and child weld (unless one is the world's),
    contype against conaffinity, not an excluded body pair (keyed by body, not weld: a static body's own)."""
    if any({int(m.pair_geom1[p]), int(m.pair_geom2[p])} == {a, b} for p in range(m.npair)):
        return True
    ba, bb = int(m.geom_bodyid[a]), int(m.geom_bodyid[b])
    wa, wb = int(m.body_weldid[ba]), int(m.body_weldid[bb])
    if wa == wb:
        return False
    pa, pb = int(m.body_weldid[m.body_parentid[wa]]), int(m.body_weldid[m.body_parentid[wb]])
    if not m.opt.disableflags & mujoco.mjtDisableBit.mjDSBL_FILTERPARENT and wa and wb and (wa == pb or wb == pa):
        return False
    if not (m.geom_contype[a] & m.geom_conaffinity[b] or m.geom_contype[b] & m.geom_conaffinity[a]):
        return False
    return (min(ba, bb) << 16) + max(ba, bb) not in set(m.exclude_signature.tolist())


def samples(m, rig: dict, f) -> list[dict]:
    """A run (a Fall or its dict) as Walker samples with every joint the model's (space/trajectory.py `joints`):
    the meshes judged in the state the proxies are in (the IK's upper gimbal is off the model's by its weld)."""
    adr = np.array([[m.jnt_qposadr[m.joint(f"{j}{i}").id] for j in rig["chain"]] for i in range(len(rig["legs"]))])
    poses, qpos = (f["poses"], f["qpos"]) if isinstance(f, dict) else (f.poses, f.qpos)
    return [{"pose": p, "joints": np.asarray(q)[adr].tolist()} for p, q in zip(poses, qpos, strict=True)]


def member(name: str, rig: dict) -> Member | None:
    """An MJCF body (twin/mjcf.py) as space/pairs.py's mechanism body: S (world, frame, drive<i>), P (plate,
    mount<i>), a leg's chain body; None: not the machine's (the ball)."""
    last, k = len(rig["bodies"]), re.fullmatch(r"([a-z_]+?)(\d+)", name)
    if name in ("world", "frame"):
        return Member(-1, -1, "static")
    if name == "plate":
        return Member(-1, -1, "platform")
    if k and k[1] == "drive":
        return Member(int(k[2]), 0, "static")
    if k and k[1] in rig["bodies"]:
        c = rig["bodies"].index(k[1]) + 1
        return Member(int(k[2]), c, "platform" if c == last else f"L{k[2]}B{c}")
    return None


def apart(m, rig: dict, table: list) -> dict:
    """Every two bodies holding proxies (or the plate cylinder) that MuJoCo does not collide -> why their parts
    cannot meet. Only two proofs: rigid together (space/pairs.py rel_dof 0: the frame and the drives, fixed, their
    parts stay as built; the plate and its bolted mounts, held by a soft weld: as built up to its softness, the
    loop's opening, which evals/contacts.py refuses past GAP_MM 1 mm (0.25 mm at most measured) — so a mount
    may sink into the plate by that much, 10× PAD, unseen), or one joint alone moves them and joint_limits JSON swept
    it over ±180° with the exact meshes (space/limits.py: contact outside its bearing zone closes a side) while
    the model limits it exactly there (space/constrain.py), so within the model's range their parts are apart
    but in the bearing (to the sweep's TOL). RuntimeError naming any pair with neither: no pair is left out
    because no run met it."""
    bodies = sorted(
        {int(m.geom_bodyid[g]) for g in range(m.ngeom) if m.geom(g).name.startswith("px_") or m.geom(g).name == "plate"}
    )
    geom = {
        b: [g for g in range(m.ngeom) if m.geom_bodyid[g] == b and m.geom_contype[g]] for b in bodies
    }  # all: the plate has two (the ball's disk, the legs' DYN disk)
    out, bad = {}, []
    for i, ba in enumerate(bodies):
        for bb in bodies[i + 1 :]:
            if any(collidable(m, x, y) for x in geom[ba] for y in geom[bb]):
                continue
            na, nb = m.body(ba).name, m.body(bb).name
            ma, mb = member(na, rig), member(nb, rig)
            if ma is None or mb is None:
                bad.append(f"{na} × {nb}: not the machine's")
            elif rel_dof(ma, mb, rig) == 0:
                out[(na, nb)] = "rigid together (rel_dof 0)"
            elif (dec := decider(ma, mb, rig)) and dec[2] and (why := _swept(m, rig, table, dec[0], dec[1])):
                out[(na, nb)] = why
            else:
                bad.append(f"{na} × {nb}: they move apart from each other, yet MuJoCo never collides them")
    if bad:
        raise RuntimeError("proxies left out with no proof (twin/proxies.py excludes):\n  " + "\n  ".join(bad))
    return out


def _swept(m, rig: dict, table: list, leg: int, j: int) -> str | None:
    """Joint j of `leg` limited in the model where its swept table closes a side (a free side: no limit, or
    ±π) -> the proof; None: the model lets it past its table."""
    name, row = rig["chain"][j], table[leg][j]
    jid = m.joint(f"{rig['chain'][j]}{leg}").id
    lim = bool(m.jnt_limited[jid])
    for side, k, free in (("min", 0, -np.pi), ("max", 1, np.pi)):
        at = float(m.jnt_range[jid][k]) if lim else free
        want = row[side]["q"] * np.pi / 180 if row[side] else free
        if abs(at - want) > 1e-9:
            return None
    sides = [f"{s} {row[s]['q']:.2f}° ({row[s]['a']} × {row[s]['b']})" for s in ("min", "max") if row[s]]
    return f"one joint, {name}{leg}: swept, it meets " + ("only at " + ", ".join(sides) if sides else "nothing")


def held(m, d, qpos, pa: str, pb: str) -> float | None:
    """mm between two proxies (in pieces: their closest pair the model collides) at this state, < 0 where
    they overlap; None: the model collides none of their pieces."""
    names = [m.geom(i).name for i in range(m.ngeom)]
    d.qpos[:] = qpos
    mujoco.mj_kinematics(m, d)
    far, fr = FAR_MM * MM, np.zeros(6)
    gaps = [
        mujoco.mj_geomDistance(m, d, ga, gb, far, fr) / MM
        for a in pieces(pa, names)
        for b in pieces(pb, names)
        if collidable(m, ga := m.geom(a).id, gb := m.geom(b).id)
    ]
    return min(gaps) if gaps else None


def judge(name, f, run, m, d, body, limited, bad: list, missing: dict) -> float:
    """One walked run's refusals into `bad` (through each other: proxies apart or never colliding; pressed
    in deeper than SINK_MM, or REST_MM where it rests) and `missing` (no proxy covers a part): a joint past
    its table raises. -> the proxies' deepest give (mm)."""
    give = 0.0
    for k, (r, qpos, t) in enumerate(zip(run, f["qpos"], f["t"], strict=True)):
        for h in r["hits"]:
            if h["kind"] == "joint" and h["joint"] not in limited:  # the walk ends here
                raise RuntimeError(
                    f"{name}: {h['joint']}{h['leg']} past its table, {h['qDeg']:.1f}° ({h['a']} × {h['b']})"
                )
            if h["kind"] == "joint" or h["d"] > 0 or body[h["a"]] == body[h["b"]]:
                continue  # a joint the model limits; apart; one rigid MJCF body
            pa, pb = covering(h["a"]), covering(h["b"])
            if not (pa and pb):
                missing.setdefault((h["a"], h["b"]), f"{name}, t {t:.2f} s")
                continue
            gap = held(m, d, qpos, pa, pb)
            if gap is None or gap > 0:
                bad.append(
                    f"{name}, t {t:.2f} s: {h['a']} × {h['b']} through each other, their proxies "
                    + ("never collide" if gap is None else f"{gap:.2f} mm apart")
                )
                continue
            give = min(give, gap)
            if -gap > SINK_MM or (-gap > REST_MM and k == len(f["t"]) - 1 and f["rest"]):
                bad.append(
                    f"{name}, t {t:.2f} s: {h['a']} × {h['b']} pressed {-gap:.2f} mm into each other"
                    + (" at rest" if -gap <= SINK_MM else "")
                )
    return -give
