"""The ball's place in the world (balance/plant.py Plant's): put on the
plate, released anywhere (a throw, host/pitch.py), taken away, flicked, and
read back. Units: mm, mm/s, rad/s (the API's), MuJoCo's m inside.

The table: the machine stands on it, its top at the lowest point of
anything fixed to the world (`lowest`); a ball reaching it has left the
machine (host/world.py fell).
"""

from __future__ import annotations

import mujoco
import numpy as np

from . import hit
from .ball import CONTACT_W, PARTS, damping_ratio, park, unpark

MM = 1e-3


def lowest(m: mujoco.MjModel) -> float:
    """m: the lowest point of the world body's geoms (meshes by their vertices) at the model's pose."""
    z = np.inf
    for g in np.flatnonzero(m.geom_bodyid == 0):
        R = np.zeros(9)
        mujoco.mju_quat2Mat(R, m.geom_quat[g])
        if m.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH:
            k = m.geom_dataid[g]
            v = m.mesh_vert[m.mesh_vertadr[k]:m.mesh_vertadr[k] + m.mesh_vertnum[k]]
            z = min(z, float((v @ R.reshape(3, 3).T)[:, 2].min() + m.geom_pos[g, 2]))
        elif m.geom_type[g] != mujoco.mjtGeom.mjGEOM_PLANE:
            z = min(z, float(m.geom_pos[g, 2] - m.geom_rbound[g]))
    return z


def add_world(spec: mujoco.MjSpec) -> None:
    """What the ball can hit besides the plate: every part's contact proxy (twin/outer.py px_*: the
    declared pairs', contype PARTS, conaffinity 0, so still none among themselves) and the table
    (a plane, placed at `lowest` once compiled)."""
    for g in spec.geoms:
        if g.name.startswith("px_"):
            g.contype = PARTS
    spec.worldbody.add_geom(name="table", type=mujoco.mjtGeom.mjGEOM_PLANE, size=[0, 0, 1], contype=PARTS,
                            conaffinity=0, group=3, rgba=[0, 0, 0, 0])


def place_table(m: mujoco.MjModel) -> float:
    """m: the table's height (`lowest`), its plane put there (if the model has one)."""
    z = lowest(m)
    if (g := mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, "table")) >= 0:
        m.geom_pos[g, 2], m.geom_sameframe[g] = z, 0  # compiled at the body's frame: no longer
    return z


class BallWorld:
    """Plant's ball methods (it has m, d, ball, plate_top, plate_frame, _forward)."""

    def _ball_world(self) -> None:
        """After compile (`table` placed): the ball's contact state `hits`
        [its spring ω, touched last step] and its constants for balance/hit.py (`_ball_b`)."""
        self.hits = np.array([CONTACT_W, 0.0])
        self._ball_b = np.zeros(12), np.zeros(2, np.int64)
        if not self.ball:
            return
        b, g = self.ball, self.m.geom("ball").id
        box = hit.bound(self.m, g, b.radius, self.table)
        self._ball_b = (np.array([self._drag.k, self._drag.km, b.mass, self.m.opt.gravity[2], CONTACT_W,
                                  damping_ratio(b.restitution), b.tau, b.tau_v, *box]),
                        np.array([self.m.joint("ball").qposadr[0], g], np.int64))

    def ball_consts(self) -> tuple[np.ndarray, np.ndarray]:
        return self._ball_b

    def place_ball(self, xy_mm=(0.0, 0.0), height_mm: float = 0.0, v_mm_s=(0.0, 0.0, 0.0)) -> None:
        """Put the ball at (x, y) on the plate top (plate frame), `height_mm`
        above touching it, moving at v (world, mm/s), not spinning. Until
        then it is parked: no contact, no weight (balance/ball.py)."""
        unpark(self.m, self.ball)
        self.hits[1] = 0.0  # a new approach: its spring from its speed
        R, x = self.plate_frame()
        local = np.array([*xy_mm, self.plate_top + self.ball.radius / MM + height_mm]) * MM
        j = self.m.joint("ball")
        self.d.qpos[j.qposadr[0]:j.qposadr[0] + 7] = [*(R @ local + x), 1, 0, 0, 0]
        self.d.qvel[j.dofadr[0]:j.dofadr[0] + 6] = [*(np.asarray(v_mm_s, float) * MM), 0, 0, 0]
        self._forward()

    def release_ball(self, p_mm, v_mm_s, spin=(0.0, 0.0, 0.0)) -> None:
        """Let the ball go anywhere: its center at p (world mm), moving at v (mm/s), spinning at
        `spin` (rad/s, world: the ball's frame is the world's at release, so its free joint's)."""
        unpark(self.m, self.ball)
        self.hits[1] = 0.0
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
        park(self.m, self.d, self.ball)
        self._forward()

    @property
    def placed(self) -> bool:
        """The ball is in play (place_ball), not parked."""
        return bool(self.ball) and self.m.geom_contype[self.m.geom("ball").id] != 0

    def kick(self, dv_mm_s) -> None:
        """Add dv (plate frame, mm/s; (2,) or (3,)) to the ball's velocity: a flick."""
        R, _ = self.plate_frame()
        j = self.m.joint("ball")
        dv = np.zeros(3)
        dv[:len(dv_mm_s)] = dv_mm_s
        self.d.qvel[j.dofadr[0]:j.dofadr[0] + 3] += R @ dv * MM

    def ball_state(self) -> dict:
        """Ball on the plate, in the plate frame: position (mm; z = gap from the
        top surface to the ball's bottom), velocity (mm/s) and spin (rad/s),
        both relative to the plate; plus world position and velocity."""
        R, x = self.plate_frame()
        j = self.m.joint("ball")
        p = self.d.qpos[j.qposadr[0]:j.qposadr[0] + 3]
        v = self.d.qvel[j.dofadr[0]:j.dofadr[0] + 3]
        local = R.T @ (p - x) / MM
        local[2] -= self.plate_top + self.ball.radius / MM
        # the plate's motion at its frame origin xpos (XBODY; BODY is at the center of mass)
        vp = np.zeros(6)
        mujoco.mj_objectVelocity(self.m, self.d, mujoco.mjtObj.mjOBJ_XBODY,
                                 self.m.body("plate").id, vp, 0)
        w_plate, v_plate = vp[:3], vp[3:] + np.cross(vp[:3], p - x)
        # a free joint's angular velocity is in the ball's own (rotating) frame
        w_ball = self.d.body("ball").xmat.reshape(3, 3) @ self.d.qvel[j.dofadr[0] + 3:j.dofadr[0] + 6]
        return {"pos": local, "vel": R.T @ (v - v_plate) / MM, "spin": R.T @ (w_ball - w_plate),
                "world": p / MM, "world_vel": v / MM}
