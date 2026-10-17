"""Which part pairs can collide, and what decides them (web/collide/pairs.js).

Every part belongs to a rigid body of the mechanism: S, everything that
does not move (the frame and every leg's drive), P, the plate with every
mount bolted to it, or a leg's chain body 1…5 (crank … fork). A pair's
relative DOF is the number of joints on the shortest path between its two
bodies through the closed chains (leg i: S –A– crank –Rc– crank_yoke –R1–
rod –Rr– rod_yoke –R2– fork –R3– P):
  0  rigid (mount–mount): decided once, it never changes
  1  one joint moves it: adjacent bodies (the joint's swept range,
     joint_limits.json) and the partners — a crank against any static part
     (A), a fork against the plate or any mount (R3) — swept the same way
  ≥2 the meshes decide, at every state
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_DRIVE = re.compile(r"^legs/leg_(\d+)/drive/")


@dataclass(frozen=True)
class Member:
    leg: int  # -1: none
    chain: int  # 0: the leg's static drive, 1…: its moving bodies (crank … mount), -1: none
    group: str  # 'static', 'platform' or 'L<leg>B<chain>'


def classifier(rig: dict):
    """part (id, name) -> Member; chain membership comes from the rig (the
    gearbox output, named under drive/, turns with the crank)."""
    body = {}
    for leg, g in enumerate(rig["legs"]):
        for k, b in enumerate(rig["bodies"]):
            for i in g["bodies"][b]:
                body[i] = (leg, k + 1)
    last = len(rig["bodies"])

    def classify(pid: str, name: str) -> Member:
        if pid in body:
            leg, chain = body[pid]
            return Member(leg, chain, "platform" if chain == last else f"L{leg}B{chain}")
        m = _DRIVE.match(name)
        if m:
            return Member(int(m[1]), 0, "static")
        if name.startswith("legs/"):
            raise ValueError(f"leg part outside the rig: {name}")
        return Member(-1, -1, "platform" if name.startswith("platform/") else "static")
    return classify


def pair_kind(a: Member, b: Member):
    if a.group == b.group:
        return "mount-mount" if a.group == "platform" and a.leg >= 0 and b.leg >= 0 and a.leg != b.leg else None
    if a.leg >= 0 and a.leg == b.leg:
        return "self"  # incl. the leg's own drive
    if a.group == "static" and b.group == "static":
        return None
    leg_a, leg_b = a.chain >= 1, b.chain >= 1
    if leg_a and leg_b:
        return "leg-leg"
    if not leg_a and not leg_b:
        return "plate-frame"
    return "leg-plate" if (b if leg_a else a).group == "platform" else "leg-frame"


def _node(p: Member, P: int) -> int:
    return 0 if p.group == "static" else P if p.group == "platform" else p.chain


def rel_dof(a: Member, b: Member, rig: dict) -> int:
    P = len(rig["bodies"])
    x, y = _node(a, P), _node(b, P)
    if x == y and x in (0, P):
        return 0
    ends = lambda n: n in (0, P)  # noqa: E731
    if ends(x) and ends(y):
        return P  # S to P: the whole pose
    if ends(x) or ends(y):
        end, c = (x, y) if ends(x) else (y, x)
        return c if end == 0 else P - c
    if a.leg == b.leg:
        return abs(x - y)
    return min(x + y, 2 * P - x - y)  # through S or through P


def decider(a: Member, b: Member, rig: dict):
    """The joint that alone moves a one-DOF pair -> (leg, joint chain index,
    adjacent) or None. Adjacent: the two bodies the joint links (contact in
    its bearing zone is by design); otherwise a partner pair."""
    if rel_dof(a, b, rig) != 1:
        return None
    P = len(rig["bodies"])
    if a.leg >= 0 and a.leg == b.leg and abs(a.chain - b.chain) == 1:
        return a.leg, min(a.chain, b.chain), True
    moving = b if _node(a, P) in (0, P) else a  # the leg body of the pair
    return moving.leg, 0 if _node(moving, P) == 1 else P - 1, False
