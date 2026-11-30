"""The ball's place in the world (balance/plant.py Plant's): put on the
plate, released anywhere (a throw, host/pitch.py), taken away, flicked, and
read back. Units: mm, mm/s, rad/s (the API's), MuJoCo's m inside.

The table: the machine stands on it, its top at the lowest point of
anything fixed to the world (`lowest`); a ball reaching it has left the
machine (host/world.py fell).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import mujoco
import numpy as np

from . import hit, impact
from . import wall as wall_
from .ball import CONTACT_W, Ball, Drag, damping_ratio, park, unpark
from .hit import PARTS

MM = 1e-3


def lowest(m: mujoco.MjModel) -> float:
    """m: the lowest point of the geoms welded to the world (the world body's and the static bodies holding the
    world's proxies, frame and drive<i>: twin/proxies.py; meshes by their vertices) at the model's pose."""
    d, z = mujoco.MjData(m), np.inf
    mujoco.mj_kinematics(m, d)
    for g in np.flatnonzero(m.body_weldid[m.geom_bodyid] == 0):
        if m.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH:
            k = m.geom_dataid[g]
            v = m.mesh_vert[m.mesh_vertadr[k]:m.mesh_vertadr[k] + m.mesh_vertnum[k]]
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
    spec.worldbody.add_geom(name="table", type=mujoco.mjtGeom.mjGEOM_PLANE, size=[0, 0, 1], contype=PARTS,
                            conaffinity=0, group=3, rgba=[0, 0, 0, 0])


def place_table(m: mujoco.MjModel, z: float | None = None) -> float:
    """m: the table's height (`lowest`, or z: the full model's, balance/visual.py), its plane put there (if any)."""
    z = lowest(m) if z is None else z
    if (g := mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, "table")) >= 0:
        m.geom_pos[g, 2], m.geom_sameframe[g] = z, 0  # compiled at the body's frame: no longer
    return z


class BallWorld:
    """Plant's ball methods (it has m, d, ball, synced, plate_top, plate_frame, view, _forward)."""

    m: mujoco.MjModel  # Plant's (declared, not set: Plant.__init__ sets them)
    d: mujoco.MjData
    ball: Ball | None
    table: float  # m
    plate_top: float  # mm
    synced: bool
    _drag: Drag | None
    if TYPE_CHECKING:
        def flush(self) -> None: ...
        def view(self) -> mujoco.MjData: ...
        def plate_frame(self) -> tuple[np.ndarray, np.ndarray]: ...
        def _forward(self) -> None: ...

    def _ball_world(self) -> None:
        """After compile (`table` placed): the ball's contact state `hits` (balance/hit.py: its spring
        ω, touched last step, its lowest z since host/world.py fell read it), its constants for
        balance/hit.py and impact.py (`_ball_b`) and the parts it alone can hit (`_parts`: off while it is parked)."""
        self.hits = np.zeros(impact.NH)  # no impact (balance/impact.py)
        self.hits[:4] = self.ball.contact_w if self.ball else CONTACT_W, 0.0, np.inf, 1.0  # compiled with the parts in
        self._ball_b = np.zeros(impact.NB), np.zeros(7, np.int64)
        m = self.m
        px = np.flatnonzero(m.geom_contype & PARTS)  # the proxies and the table (add_world)
        bodies = np.unique(m.geom_bodyid[px])
        other = m.geom_contype & ~PARTS  # each body's bits but the ball's: its proxies' DYN, its other geoms'
        rest = [int(np.bitwise_or.reduce(other[m.geom_bodyid == b])) for b in bodies]
        self._px = px.astype(np.int64), np.array([[b, r | PARTS, r] for b, r in zip(bodies, rest, strict=True)], np.int64).reshape(-1, 3)
        if not self.ball or self._drag is None:
            return
        b, g, plate = self.ball, m.geom("ball").id, m.body("plate").id
        box = hit.bound(m, g, b.radius, self.table)
        rp = float(m.geom("plate").size[0])  # the plate's cylinder (twin/mjcf.py), centered on its body
        self._ball_b = (np.array([self._drag.k, self._drag.km, b.mass, b.contact_w,
                                  damping_ratio(b.restitution), b.tau, b.tau_v, *box, rp + b.radius,
                                  self.plate_top * MM, rp - b.radius, b.restitution, b.mu, b.ex, b.k,
                                  *m.body_ipos[plate], *np.zeros(impact.NB - 21)]),
                        np.array([m.joint("ball").dofadr[0], m.joint("ball").qposadr[0], g, m.body("ball").id, plate,
                                  m.jnt_dofadr[m.body_jntadr[plate]], m.jnt_qposadr[m.body_jntadr[plate]]], np.int64))
        self._parts(False)  # it starts parked

    def _parts(self, on: bool) -> None:
        """The parts only the ball can hit in the world or out of it (balance/hit.py parts: the kernel
        keeps them in only where the ball can reach them; a parked ball's are out)."""
        hit.parts(self.hits, on, self.m.geom_contype, self.m.body_contype, *self._px)

    def set_wall(self, wall, center_mm=None) -> None:
        """A wall (balance/wall.py Wall; the plate's center at home, world mm) the ball bounces off, or none (None):
        written into the ball's constants in place (the kernel holds the same array)."""
        B = self._ball_b[0]
        B[wall_.ON:wall_.EXW + 1] = 0.0 if wall is None else wall.slots(center_mm)

    def ball_consts(self) -> tuple[np.ndarray, np.ndarray]:
        return self._ball_b

    def contact(self) -> tuple:
        """The ball's contact state (balance/hit.py hits, its solref): for `set_contact`."""
        g = self.m.geom("ball").id if self.ball else None
        return self.hits.copy(), None if g is None else self.m.geom_solref[g].copy()

    def set_contact(self, c: tuple) -> None:
        """Back to a `contact` state: hits, the ball's solref, its impact's frictionless contact (balance/impact.py)
        and the parts in or out as it says."""
        hits, solref = c
        on = bool(hits[3])  # read first: `hits` may be self.hits
        self.hits[:] = hits
        if solref is not None:
            g = self.m.geom("ball").id
            self.m.geom_solref[g], self.m.geom_condim[g] = solref, 1 if hits[impact.LATCH] > 0 else impact.CONDIM
        self.hits[3] = 0.0 if on else 1.0  # written whatever the arrays hold now (hit.parts writes on a change)
        self._parts(on)

    def _unpark(self) -> Ball:
        """The ball in play (balance/ball.py unpark), the parts with it; a new approach (its spring
        from its speed), its lowest z anew. It: the ball (no ball: unpark's ValueError)."""
        if (ball := self.ball) is None:
            raise ValueError("this plant has no ball")  # unpark's, before it touches anything
        unpark(self.m, ball)
        self._parts(True)
        self.hits[1], self.hits[2], self.hits[impact.LATCH:] = 0.0, np.inf, 0.0
        return ball
    def place_ball(self, xy_mm=(0.0, 0.0), height_mm: float = 0.0, v_mm_s=(0.0, 0.0, 0.0)) -> None:
        """Put the ball at (x, y) on the plate top (plate frame), `height_mm`
        above touching it, moving at v (world, mm/s), not spinning. Until
        then it is parked: no contact, no weight (balance/ball.py)."""
        self.flush()  # d at the clock before it is set
        ball = self._unpark()
        R, x = self.plate_frame()
        local = np.array([*xy_mm, self.plate_top + ball.radius / MM + height_mm]) * MM
        j = self.m.joint("ball")
        self.d.qpos[j.qposadr[0]:j.qposadr[0] + 7] = [*(R @ local + x), 1, 0, 0, 0]
        self.d.qvel[j.dofadr[0]:j.dofadr[0] + 6] = [*(np.asarray(v_mm_s, float) * MM), 0, 0, 0]
        self._forward()

    def release_ball(self, p_mm, v_mm_s, spin=(0.0, 0.0, 0.0)) -> None:
        """Let the ball go anywhere: its center at p (world mm), moving at v (mm/s), spinning at
        `spin` (rad/s, world: the ball's frame is the world's at release, so its free joint's)."""
        self.flush()  # d at the clock before it is set
        self._unpark()
        j = self.m.joint("ball")
        self.d.qpos[j.qposadr[0]:j.qposadr[0] + 7] = [*(np.asarray(p_mm, float) * MM), 1, 0, 0, 0]
        self.d.qvel[j.dofadr[0]:j.dofadr[0] + 6] = [*(np.asarray(v_mm_s, float) * MM), *np.asarray(spin, float)]
        self._forward()

    def penetration(self) -> tuple[float, str | None]:
        """(mm, geom) of the ball's deepest contact as the model now stands (0, None: none)."""
        g, c = self.m.geom("ball").id, self.d.contact
        pair, depth = c.geom[:self.d.ncon], -c.dist[:self.d.ncon] / MM
        mine = np.flatnonzero((pair == g).any(1) & (depth > 0))
        if not len(mine):
            return 0.0, None
        k = mine[np.argmax(depth[mine])]
        return float(depth[k]), self.m.geom(int(pair[k, 1] if pair[k, 0] == g else pair[k, 0])).name

    def park_ball(self) -> None:
        """Take the ball out of the world again (balance/ball.py park)."""
        self.flush()  # d at the clock before it is set
        park(self.m, self.d, self.ball)
        self.hits[impact.LATCH:] = 0.0
        self._parts(False)
        self._forward()

    @property
    def placed(self) -> bool:
        """The ball is in play (place_ball), not parked."""
        return bool(self.ball) and self.m.geom_contype[self.m.geom("ball").id] != 0

    def kick(self, dv_mm_s) -> None:
        """Add dv (plate frame, mm/s; (2,) or (3,)) to the ball's velocity: a flick."""
        self.flush()  # d at the clock before it is set
        R, _ = self.plate_frame()
        j = self.m.joint("ball")
        dv = np.zeros(3)
        dv[:len(dv_mm_s)] = dv_mm_s
        self.d.qvel[j.dofadr[0]:j.dofadr[0] + 3] += R @ dv * MM
        self.synced = False  # d's velocities are now stale for view() (step_py's rule)

    def _ball_ids(self) -> tuple:
        """(ball qpos, ball dof, ball body, plate body) addresses: the name lookups once (each ~1 µs)."""
        ids = self.__dict__.get("_ballids")
        if ids is None:
            m = self.m
            j = m.joint("ball")
            ids = self._ballids = (int(j.qposadr[0]), int(j.dofadr[0]), m.body("ball").id, m.body("plate").id)
        return ids

    def ball_state(self) -> dict:
        """Ball on the plate, in the plate frame: position (mm; z = gap from the
        top surface to the ball's bottom), velocity (mm/s) and spin (rad/s),
        both relative to the plate; plus world position and velocity. (One view, its rows by
        address, the cross product written out as numpy's: the same bits as by name and np.cross.)"""
        qa, da, bb, pb = self._ball_ids()
        if (ball := self.ball) is None:
            raise ValueError("this plant has no ball")  # unreachable: _ball_ids raised
        rd = self.view()  # balance/reads.py: its own arrays untouched
        R, x = rd.xmat[pb].reshape(3, 3).copy(), rd.xpos[pb].copy()  # plate_frame()
        p = rd.qpos[qa:qa + 3]  # d's, or carried to now within a macro (balance/macro.py)
        v = rd.qvel[da:da + 3]
        local = R.T @ (p - x) / MM
        local[2] -= self.plate_top + ball.radius / MM
        # the plate's motion at its frame origin xpos (XBODY; BODY is at the center of mass)
        vp = np.zeros(6)
        mujoco.mj_objectVelocity(self.m, rd, mujoco.mjtObj.mjOBJ_XBODY, pb, vp, 0)
        (a0, a1, a2), (b0, b1, b2) = vp[:3].tolist(), (p - x).tolist()
        w_plate, v_plate = vp[:3], vp[3:] + np.array([a1 * b2 - a2 * b1, a2 * b0 - a0 * b2, a0 * b1 - a1 * b0])
        # a free joint's angular velocity is in the ball's own (rotating) frame
        w_ball = rd.xmat[bb].reshape(3, 3) @ rd.qvel[da + 3:da + 6]
        return {"pos": local, "vel": R.T @ (v - v_plate) / MM, "spin": R.T @ (w_ball - w_plate),
                "world": p / MM, "world_vel": v / MM}
