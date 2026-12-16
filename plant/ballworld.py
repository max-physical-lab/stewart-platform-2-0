"""The ball's place in the world (plant/plant.py's `world`): put on the
plate, released anywhere (a throw, host/world/pitch.py), taken away, flicked, and
its contact state. Reads of it are plant/reads.py's (`ball_state`). Units: mm, mm/s, rad/s (the API's), MuJoCo's m inside.

The table: the machine stands on it, its top at the lowest point of
anything fixed to the world (`lowest`); a ball reaching it has left the
machine (host/world/world.py fell).
"""

from __future__ import annotations

import mujoco
import numpy as np

from plant import hit, impact, rolling
from hw.ball import CONTACT_W, Ball, damping_ratio
from plant.ballbody import Drag, park, unpark
from plant.hit import PARTS
from core.units import MM


def lowest(m: mujoco.MjModel) -> float:
    """m: the lowest point of the geoms welded to the world (the world body's and the static bodies holding the
    world's proxies, frame and drive<i>: twin/proxies.py; meshes by their vertices) at the model's pose."""
    d, z = mujoco.MjData(m), np.inf
    mujoco.mj_kinematics(m, d)
    for g in np.flatnonzero(m.body_weldid[m.geom_bodyid] == 0):
        if m.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH:
            k = m.geom_dataid[g]
            v = m.mesh_vert[m.mesh_vertadr[k] : m.mesh_vertadr[k] + m.mesh_vertnum[k]]
            z = min(z, float((v @ d.geom_xmat[g].reshape(3, 3).T)[:, 2].min() + d.geom_xpos[g, 2]))
        elif m.geom_type[g] != mujoco.mjtGeom.mjGEOM_PLANE:
            z = min(z, float(d.geom_xpos[g, 2] - m.geom_rbound[g]))
    return z


def add_world(spec: mujoco.MjSpec) -> None:
    """What the ball can hit besides the plate: every part's contact proxy (twin/proxies.py px_*: contype
    PARTS added to their own DYN, which meets the machine's) and the table (a plane, contype PARTS,
    conaffinity 0: nothing but the ball; placed at `lowest` once compiled)."""
    for g in spec.geoms:
        if g.name.startswith("px_"):
            g.contype |= PARTS
    spec.worldbody.add_geom(
        name="table",
        type=mujoco.mjtGeom.mjGEOM_PLANE,
        size=[0, 0, 1],
        contype=PARTS,
        conaffinity=0,
        group=3,
        rgba=[0, 0, 0, 0],
    )


def place_table(m: mujoco.MjModel, z: float | None = None) -> float:
    """m: the table's height (`lowest`, or z: the full model's, plant/visual.py), its plane put there (if any)."""
    z = lowest(m) if z is None else z
    if (g := mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, "table")) >= 0:
        m.geom_pos[g, 2], m.geom_sameframe[g] = z, 0  # compiled at the body's frame: no longer
    return z


class BallWorld:
    """The ball's contact state (`hits`: plant/hit.py, plant/impact.py), its constants (`consts`) and the parts it alone
    can hit (`px`: off while it is parked), and the writes that put it on the plate, release it, take it away and flick it.
    Owns hits, consts and px; m and d are Plant's, shared (written here, never reassigned). The caller (Plant) flushes
    a pending macro before a write and marks the reads stale after one."""

    def __init__(
        self, m: mujoco.MjModel, d: mujoco.MjData, ball: Ball | None, table: float, plate_top: float, drag: Drag | None
    ):
        """table: m, the table's height (`place_table`). plate_top: mm above the plate body origin. drag: the ball's air
        (None: no ball). Its contact state is that of a parked ball (the parts out)."""
        self.m, self.d, self.ball, self.table, self.plate_top, self._drag = m, d, ball, table, plate_top, drag
        self.gone: dict | None = (
            None  # why and where the ball last left the world (park_ball); cleared when it is put back (unpark_ball)
        )
        self.hits = np.zeros(rolling.NH)  # no impact (plant/impact.py), off the plate (plant/rolling.py)
        self.hits[:4] = ball.contact_w if ball else CONTACT_W, 0.0, np.inf, 1.0  # compiled with the parts in
        self.consts = np.zeros(rolling.NB), np.zeros(7, np.int64)
        px = np.flatnonzero(m.geom_contype & PARTS)  # the proxies and the table (add_world)
        bodies = np.unique(m.geom_bodyid[px])
        other = m.geom_contype & ~PARTS  # each body's bits but the ball's: its proxies' DYN, its other geoms'
        rest = [int(np.bitwise_or.reduce(other[m.geom_bodyid == b])) for b in bodies]
        self.px = (
            px.astype(np.int64),
            np.array([[b, r | PARTS, r] for b, r in zip(bodies, rest, strict=True)], np.int64).reshape(-1, 3),
        )
        if not ball or drag is None:
            return
        b, g, plate = ball, m.geom("ball").id, m.body("plate").id
        box = hit.bound(m, g, b.radius, table)
        rp = float(m.geom("plate").size[0])  # the plate's cylinder (twin/mjcf.py), centered on its body
        self.consts = (
            np.array(
                [
                    drag.k,
                    drag.km,
                    b.mass,
                    b.contact_w,
                    damping_ratio(b.restitution),
                    b.tau,
                    b.tau_v,
                    *box,
                    rp + b.radius,
                    plate_top * MM,
                    rp - b.radius,
                    b.restitution,
                    b.mu,
                    b.ex,
                    b.k,
                    *m.body_ipos[plate],
                    b.breakaway / b.radius,
                    b.roll / b.radius,
                ]
            ),
            np.array(
                [
                    m.joint("ball").dofadr[0],
                    m.joint("ball").qposadr[0],
                    g,
                    m.body("ball").id,
                    plate,
                    m.jnt_dofadr[m.body_jntadr[plate]],
                    m.jnt_qposadr[m.body_jntadr[plate]],
                ],
                np.int64,
            ),
        )
        self._parts(False)  # it starts parked

    def _parts(self, on: bool) -> None:
        """The parts only the ball can hit in the world or out of it (plant/hit.py parts: the kernel
        keeps them in only where the ball can reach them; a parked ball's are out)."""
        hit.parts(self.hits, on, self.m.geom_contype, self.m.body_contype, *self.px)

    def contact(self) -> tuple:
        """The ball's contact state (plant/hit.py hits, its solref): for `set_contact`."""
        g = self.m.geom("ball").id if self.ball else None
        return self.hits.copy(), None if g is None else self.m.geom_solref[g].copy()

    def set_contact(self, c: tuple) -> None:
        """Back to a `contact` state: hits, the ball's solref, its impact's frictionless contact (plant/impact.py)
        and the parts in or out as it says."""
        hits, solref = c
        on = bool(hits[3])  # read first: `hits` may be self.hits
        self.hits[:] = hits
        if solref is not None:
            g = self.m.geom("ball").id
            self.m.geom_solref[g], self.m.geom_condim[g] = solref, 1 if hits[impact.LATCH] > 0 else impact.CONDIM
        self.hits[3] = 0.0 if on else 1.0  # written whatever the arrays hold now (hit.parts writes on a change)
        self._parts(on)

    def unpark_ball(self) -> Ball:
        """The ball in play (plant/ballbody.py unpark), the parts with it; a new approach (its spring
        from its speed), its lowest z anew. No ball: unpark's ValueError, before anything changes."""
        if (ball := self.ball) is None:
            raise ValueError("this plant has no ball")  # unpark's, before it touches anything
        unpark(self.m, ball)
        self.gone = None
        self._parts(True)
        self.hits[1], self.hits[2], self.hits[impact.LATCH :] = 0.0, np.inf, 0.0
        return ball

    def put_on_plate(self, ball: Ball, R: np.ndarray, x: np.ndarray, xy_mm, height_mm: float, v_mm_s) -> None:
        """Put the unparked ball at (x, y) on the plate top (the plate frame R, origin x), `height_mm` above touching it,
        moving at v (world, mm/s), not spinning."""
        local = np.array([*xy_mm, self.plate_top + ball.radius / MM + height_mm]) * MM
        j = self.m.joint("ball")
        self.d.qpos[j.qposadr[0] : j.qposadr[0] + 7] = [*(R @ local + x), 1, 0, 0, 0]
        self.d.qvel[j.dofadr[0] : j.dofadr[0] + 6] = [*(np.asarray(v_mm_s, float) * MM), 0, 0, 0]

    def release(self, p_mm, v_mm_s, spin=(0.0, 0.0, 0.0)) -> None:
        """The unparked ball's center at p (world mm), moving at v (mm/s), spinning at `spin` (rad/s, world: the ball's frame
        is the world's at release, so its free joint's)."""
        j = self.m.joint("ball")
        self.d.qpos[j.qposadr[0] : j.qposadr[0] + 7] = [*(np.asarray(p_mm, float) * MM), 1, 0, 0, 0]
        self.d.qvel[j.dofadr[0] : j.dofadr[0] + 6] = [*(np.asarray(v_mm_s, float) * MM), *np.asarray(spin, float)]

    def kick(self, R: np.ndarray, dv_mm_s) -> None:
        """Add dv (plate frame R, mm/s; (2,) or (3,)) to the ball's velocity: a flick."""
        j = self.m.joint("ball")
        dv = np.zeros(3)
        dv[: len(dv_mm_s)] = dv_mm_s
        self.d.qvel[j.dofadr[0] : j.dofadr[0] + 3] += R @ dv * MM

    def penetration(self) -> tuple[float, str | None]:
        """(mm, geom) of the ball's deepest contact as the model now stands (0, None: none)."""
        g, c = self.m.geom("ball").id, self.d.contact
        pair, depth = c.geom[: self.d.ncon], -c.dist[: self.d.ncon] / MM
        mine = np.flatnonzero((pair == g).any(1) & (depth > 0))
        if not len(mine):
            return 0.0, None
        k = mine[np.argmax(depth[mine])]
        return float(depth[k]), self.m.geom(int(pair[k, 1] if pair[k, 0] == g else pair[k, 0])).name

    def park_ball(self, why: str = "removed") -> None:
        """Take the ball out of the world again (plant/ballbody.py park), its parts with it. `gone` keeps when, where (world mm) and why."""
        if self.placed and self.ball is not None:
            j = self.m.joint("ball").qposadr[0]
            self.gone = {
                "t": round(float(self.d.time), 3),
                "at": [round(float(x), 1) for x in self.d.qpos[j : j + 3] * 1e3],
                "why": why,
            }
        park(self.m, self.d, self.ball)
        self.hits[impact.LATCH :] = 0.0
        self._parts(False)

    @property
    def placed(self) -> bool:
        """The ball is in play (put_on_plate), not parked."""
        return bool(self.ball) and self.m.geom_contype[self.m.geom("ball").id] != 0
