"""plant/through.py: `collidable` is MuJoCo's own contact filter, and every two proxy bodies the model does not
collide are proven unable to meet (`apart`): rigid together, or one joint the model limits where its sweep closes.
Nothing is left out because no run met it (docs/pitfalls.md#contact-proxy-dynamic)."""

import itertools
import math

import mujoco
import numpy as np
import pytest

from kin.crank import CrankIK
from plant.plant import Plant
from plant.through import apart, collidable

TOY = """<mujoco><worldbody>
  <body name="s1"><geom name="s1" type="sphere" size="1" contype="4" conaffinity="4"/></body>
  <body name="s2"><geom name="s2" type="sphere" size="1" contype="4" conaffinity="4"/></body>
  <geom name="w" type="sphere" size="1" contype="4" conaffinity="4"/>
  <body name="c1"><joint type="hinge"/><geom name="c1" type="sphere" size="1" contype="4" conaffinity="4"/>
    <body name="c2"><joint type="hinge"/><geom name="c2" type="sphere" size="1" contype="4" conaffinity="4"/>
      <body name="c3"><joint type="hinge"/><geom name="c3" type="sphere" size="1" contype="4" conaffinity="4"/>
        <geom name="c3b" type="sphere" size="1" contype="2" conaffinity="2"/></body></body></body>
  <body name="f"><freejoint/><geom name="f" type="sphere" size="1" contype="4" conaffinity="6"/>
    <body name="f2"><geom name="f2" type="sphere" size="1" contype="4" conaffinity="4"/></body></body>
</worldbody><contact><exclude body1="s1" body2="c2"/><exclude body1="c1" body2="c3"/></contact></mujoco>"""


@pytest.mark.parametrize("filterparent", [True, False])
def test_collidable_is_mujocos_filter(filterparent):
    """Every geom on one point: MuJoCo's contacts are exactly the pairs `collidable` names (static bodies of
    the world's weld, parent and child, a body welded to its parent, excludes by body, contype bits)."""
    m = mujoco.MjModel.from_xml_string(TOY)
    if not filterparent:
        m.opt.disableflags |= mujoco.mjtDisableBit.mjDSBL_FILTERPARENT
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    got = {frozenset((int(c.geom1), int(c.geom2))) for c in d.contact[: d.ncon]}
    want = {frozenset((a, b)) for a, b in itertools.combinations(range(m.ngeom), 2) if collidable(m, a, b)}
    assert got == want and len(want) > 5, sorted(tuple(m.geom(g).name for g in p) for p in got ^ want)


@pytest.fixture(scope="module")
def model(mjcf_path):
    return mujoco.MjModel.from_xml_path(str(mjcf_path))


def test_every_proxy_pair_collides_or_is_proven(model, rig_json, joint_limits_json):
    """The pairs the model leaves out are exactly the designed ones, each with its proof."""
    why = apart(model, rig_json, joint_limits_json["table"])
    kin, n = rig_json["bodies"], len(rig_json["legs"])
    one = {frozenset((f"{a}{i}", f"{b}{i}")) for i in range(n) for a, b in zip(["drive", *kin[:-1]], kin, strict=True)}
    rigid = {frozenset((f"mount{i}", "plate")) for i in range(n)} | {
        frozenset(("frame", f"drive{i}")) for i in range(n)
    }
    rigid |= {
        frozenset((f"{k}{a}", f"{k}{b}")) for k in ("mount", "drive") for a, b in itertools.combinations(range(n), 2)
    }
    assert {frozenset(k) for k in why} == one | rigid
    assert all(why[k].startswith("one joint, ") == (frozenset(k) in one) for k in why), why
    assert all(why[k] == "rigid together (rel_dof 0)" for k in why if frozenset(k) in rigid)


def test_an_unproven_exclude_is_refused(mjcf_path, rig_json, joint_limits_json):
    """An exclude between bodies that move apart (crank0 × rod3), or a limit past the joint's table (R1 of leg 0
    opened 5°): `apart` names it; nothing is left out unproven."""
    spec = mujoco.MjSpec.from_file(str(mjcf_path))
    e = spec.add_exclude()
    e.bodyname1, e.bodyname2 = "crank0", "rod3"
    with pytest.raises(RuntimeError, match="crank0 × rod3"):
        apart(spec.compile(), rig_json, joint_limits_json["table"])
    spec = mujoco.MjSpec.from_file(str(mjcf_path))
    spec.joint("R10").range[0] -= 0.087  # in place: the spec's own array
    with pytest.raises(RuntimeError, match="crank_yoke0 × rod0"):
        apart(spec.compile(), rig_json, joint_limits_json["table"])


def test_commanded_motion_meets_no_proxy(motion_space_json):
    """What makes commanded runs bit for bit the surveyed-pairs model's (Balance MC, Catch drop, Return bench,
    perfmodes --inline digests, compared when the proxies became all-dynamic): powered, streamed around home in
    heave, roll, pitch and yaw at once, no two proxies (nor a proxy and the plate cylinder) ever touch, so the
    extra pairs add no constraint and change no step."""
    p = Plant("golf", fast=False)
    ik, home = CrankIK(p.rig), np.asarray(motion_space_json["home"]["pose"], float)
    names = [p.m.geom(i).name for i in range(p.m.ngeom)]
    part = [n.startswith("px_") or n == "plate" for n in names]
    touched = set()
    while p.s < 6000:
        w = 2 * math.pi * p.t
        q = ik.solve(home + [0, 0, 20 * math.sin(2 * w), 5 * math.sin(3 * w), 5 * math.cos(3 * w), 8 * math.sin(w)])
        p.f5(p.ratio * q, 3000.0, 0)
        for _ in range(12):
            p.step()
            touched |= {
                (names[c.geom1], names[c.geom2]) for c in p.d.contact[: p.d.ncon] if part[c.geom1] and part[c.geom2]
            }
    assert not touched, sorted(touched)[:8]
