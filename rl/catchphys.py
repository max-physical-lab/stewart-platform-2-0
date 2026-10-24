"""The Catch step's physics: the RL model (rl/model.py) stepped with the plant's own ball laws, per env, in numba.

`mujoco.rollout` (rl/env.py's Balance step) has no hook between steps, so it cannot fire balance/impact.py's event
map. Here every env owns an MjModel and MjData (a golf and a ping-pong pair, the one in play selected by `World.put_pair`)
and one kernel runs the plant's step (balance/plant.py step_py) on them: balance/hit.py `before` (the contact spring
for this approach, the sub-steps near the plate, the air: drag and Magnus), balance/impact.py `strike` (the Routh–
Coulomb touchdown with μ and e_x; the plate takes the reaction as an applied wrench), `mj_step` called by symbol, and
`after`. Not re-derived: those functions are called as the plant calls them.

The plate here is six pose joints (rl/model.py), not the plant's free joint; the two laws read the free joint's qpos
(position, quaternion) and qvel (velocity, local ω), so each sub-step the plate's state is written in that form into
a scratch pair (`virtual`: plate 7/6, the ball's 7/6 after it) and the ball's velocity change is copied back. The
rest of the machine (legs, parts, table) is not in this model: nothing there for the ball to hit but the plate; a ball
past the plate's rim falls away (the env ends the episode).

State rows (`st`): [t, qpos (13), qvel (12)] after each MuJoCo step, rl/model.py's layout (plate x y z yaw pitch roll,
then the ball's free joint).
Units: MuJoCo's (m, rad, s); ctrl = rl/drivekern.py's actuator inputs.
"""

from __future__ import annotations

import copy
import math

import llvmlite.binding as llvm
import mujoco
import numba
import numpy as np
from numba import types
from numba.extending import intrinsic

from balance import hit, impact
from balance.ball import AIR, CONTACT_W, Ball, damping_ratio, unpark
from balance.mjlib import LIBMUJOCO
from balance.stepper import timestep
from source.jitcache import fresh

from . import model as RM

fresh(__file__)

NQ, NV, NU = 13, 12, 12
NS = 1 + NQ + NV  # a state row
GRAV = np.array([0.0, 0.0, -9.81])
# pointer table columns (addresses of one env's model and data arrays, as the plant's kernel is handed them)
(T_M, T_D, T_QPOS, T_QVEL, T_CTRL, T_XFRC, T_XPOS, T_XMAT, T_SOLREF, T_CDIM, T_TSTEP, T_GCT, T_BCT) = range(13)
NT = 13


llvm.load_library_permanently(LIBMUJOCO)
_mj_step = types.ExternalFunction("mj_step", types.void(types.uintp, types.uintp))


@intrinsic
def _pf(typingctx, addr):
    def codegen(context, builder, signature, args):
        return builder.inttoptr(args[0], context.get_value_type(signature.return_type))
    return types.CPointer(types.float64)(types.int64), codegen


@intrinsic
def _pi(typingctx, addr):
    def codegen(context, builder, signature, args):
        return builder.inttoptr(args[0], context.get_value_type(signature.return_type))
    return types.CPointer(types.int32)(types.int64), codegen


@numba.njit(cache=True, inline="always")
def virtual(q, v, center, vq, vv):
    """The plate's free-joint form (position of its frame's origin, quaternion w x y z; velocity, ω in its frame) from its
    six joints (x y z slides, then yaw, pitch, roll hinges: R = Rz·Ry·Rx), the ball's joint after it."""
    sy, cy = math.sin(0.5 * q[3]), math.cos(0.5 * q[3])
    sp, cp = math.sin(0.5 * q[4]), math.cos(0.5 * q[4])
    sr, cr = math.sin(0.5 * q[5]), math.cos(0.5 * q[5])
    vq[0], vq[1], vq[2] = center[0] + q[0], center[1] + q[1], center[2] + q[2]
    vq[3], vq[4] = cr * cp * cy + sr * sp * sy, sr * cp * cy - cr * sp * sy
    vq[5], vq[6] = cr * sp * cy + sr * cp * sy, cr * cp * sy - sr * sp * cy
    th, ph = q[4], q[5]
    sth, cth, sph, cph = math.sin(th), math.cos(th), math.sin(ph), math.cos(ph)
    yd, td, rd = v[3], v[4], v[5]
    vv[0], vv[1], vv[2] = v[0], v[1], v[2]
    vv[3], vv[4], vv[5] = rd - yd * sth, td * cph + yd * sph * cth, -td * sph + yd * cph * cth
    for i in range(7):
        vq[7 + i] = q[6 + i]
    for i in range(6):
        vv[6 + i] = v[6 + i]


@numba.njit(cache=True, parallel=True, nogil=True)
def advance(tab, ns, U, hits, Bc, HB, center, span, st, fb_all):
    """Every env's `ns` MuJoCo steps of `span` s (the plant's step_py on each): actuator inputs U (B, ns, ≥ 12) in, the
    state after each step into st (B, ns, NS). Mutates each env's MjData, its ball geom's solref and condim, and hits."""
    B = tab.shape[0]
    empty_i, empty_p = np.zeros(0, np.int64), np.zeros((0, 3), np.int64)
    push = np.zeros(3)
    for e in numba.prange(B):
        t = tab[e]
        m, d = np.uintp(t[T_M]), np.uintp(t[T_D])
        qpos, qvel, ctrl = numba.carray(_pf(t[T_QPOS]), (NQ,)), numba.carray(_pf(t[T_QVEL]), (NV,)), numba.carray(_pf(t[T_CTRL]), (NU,))  # pyright: ignore[reportPrivateImportUsage, reportCallIssue]  # numba intrinsics: no stubs
        xfrc = numba.carray(_pf(t[T_XFRC]), (3, 6))
        xpos, xmat = numba.carray(_pf(t[T_XPOS]), (3, 3)), numba.carray(_pf(t[T_XMAT]), (3, 9))
        solref, cdim = numba.carray(_pf(t[T_SOLREF]), (2, 2)), numba.carray(_pi(t[T_CDIM]), (2,))
        tstep = numba.carray(_pf(t[T_TSTEP]), (1,))
        gct, bct = numba.carray(_pi(t[T_GCT]), (2,)), numba.carray(_pi(t[T_BCT]), (3,))
        Be, He, h, fb = Bc[e], HB[e], hits[e], fb_all[e]
        plate = He[hit.PLATE]
        vq, vv = np.empty(14), np.empty(12)
        for s in range(ns):
            for i in range(NU):
                ctrl[i] = U[e, s, i]
            virtual(qpos, qvel, center, vq, vv)
            k = hit.before(h, vq, vv, xpos, xmat, solref, gct, bct, Be, He, empty_i, empty_p, span, push, fb)
            xfrc[He[hit.BODY], 0], xfrc[He[hit.BODY], 1], xfrc[He[hit.BODY], 2] = fb[0], fb[1], fb[2]
            if k > 1:
                tstep[0] = span / k
            for j in range(k):
                if j:
                    virtual(qpos, qvel, center, vq, vv)
                    hit.sub_air(h, vq, vv, Be, He, push, fb[6:])
                    xfrc[He[hit.BODY], 0], xfrc[He[hit.BODY], 1], xfrc[He[hit.BODY], 2] = fb[6], fb[7], fb[8]
                virtual(qpos, qvel, center, vq, vv)
                fired = impact.strike(h, vq, vv, cdim, xfrc[plate], Be, He, span / k, fb[9:15])
                if fired:  # the ball's velocity after the touchdown's impulse (its spin too)
                    for i in range(6):
                        qvel[6 + i] = vv[6 + i]
                _mj_step(m, d)
                if fired:
                    for c in range(6):
                        xfrc[plate, c] -= fb[9 + c]
            if k > 1:
                tstep[0] = span
            virtual(qpos, qvel, center, vq, vv)
            hit.after(h, vq, vv, Be, He, span, fb, GRAV)
            st[e, s, 0] = 0.0
            for i in range(NQ):
                st[e, s, 1 + i] = qpos[i]
            for i in range(NV):
                st[e, s, 1 + NQ + i] = qvel[i]
    return st


def consts(m: mujoco.MjModel, ball: Ball, box: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(B, HB) of balance/hit.py and impact.py for this model and ball, the plant's layout (balance/ballworld.py
    `_ball_world`) with the plate's free joint virtual (`virtual`: plate at 0, ball at 7 in qpos, plate at 0, ball at 6
    in qvel); the table far below (the plate is all there is)."""
    g, plate = m.geom("ball").id, m.body("plate").id
    rp = float(m.geom("plate").size[0])
    top = float(m.geom("plate").pos[2] + m.geom("plate").size[1])
    kd = 0.5 * AIR * ball.cd * math.pi * ball.radius ** 2
    km = 0.5 * AIR * math.pi * ball.radius ** 3
    b = np.zeros(impact.NB)
    b[:7] = kd, km, ball.mass, CONTACT_W, damping_ratio(ball.restitution), ball.tau, ball.tau_v
    b[hit.BOX:hit.BOX + 4] = box
    b[hit.RP], b[hit.TOP], b[hit.RIN] = rp + ball.radius, top, rp - ball.radius
    b[impact.E], b[impact.MU], b[impact.EX], b[impact.KI] = ball.restitution, ball.mu, ball.ex, ball.k
    b[impact.IPOS:impact.IPOS + 3] = m.body_ipos[plate]
    hb = np.array([6, 7, g, m.body("ball").id, plate, 0, 0], np.int64)  # DOF QADR GEOM BODY PLATE PDOF PQADR
    return b, hb


class Pair:
    """One ball type's model and data for one env, and the addresses of what the kernel touches."""

    def __init__(self, base: mujoco.MjModel, ball: Ball):
        self.m = copy.copy(base)
        self.d = mujoco.MjData(self.m)
        self.ball = ball
        m, d = self.m, self.d
        self.row = np.array([m._address, d._address, d.qpos.ctypes.data, d.qvel.ctypes.data, d.ctrl.ctypes.data,
                             d.xfrc_applied.ctypes.data, d.xpos.ctypes.data, d.xmat.ctypes.data, m.geom_solref.ctypes.data,
                             m.geom_condim.ctypes.data, timestep(m).ctypes.data, m.geom_contype.ctypes.data,
                             m.body_contype.ctypes.data], np.int64)
        self.g, self.b = m.geom("ball").id, m.body("ball").id


class World:
    """B envs' physics. `models`: ball name -> the unparked-ball RL model (rl/model.py build with air False)."""

    def __init__(self, law: dict, B: int, balls=("golf", "pingpong"), substeps: int = RM.SUBSTEPS):
        self.law, self.B, self.substeps = law, B, substeps
        self.span = 1.0 / (law["rate"] * substeps)
        self.base = {n: RM.build({**law, "ball": n}, substeps=substeps, air=False) for n in balls}
        self.box = {n: hit.bound(self.base[n], self.base[n].geom("ball").id, RM.ball_of({**law, "ball": n}).radius, -1e3) for n in balls}
        self.pairs = {n: [Pair(self.base[n], RM.ball_of({**law, "ball": n})) for _ in range(B)] for n in balls}
        self.tab = np.zeros((B, NT), np.int64)
        self.hits, self.Bc, self.HB = np.zeros((B, impact.NH)), np.zeros((B, impact.NB)), np.zeros((B, 7), np.int64)
        self.cur: list[Pair | None] = [None] * B
        self.center = np.asarray(law["plate"]["center"], float) * RM.MM
        self.fb = np.zeros((B, 15))
        for n, ps in self.pairs.items():  # nominal in play until put
            for e, p in enumerate(ps):
                self.put_pair(e, n, p.ball)

    def put_pair(self, e: int, name: str, ball: Ball) -> Pair:
        """Env e plays `ball` (its type `name`'s model, its draws written into it): the ball unparked, the contact state clear."""
        p = self.pairs[name][e]
        m, d = p.m, p.d
        p.ball = ball
        m.body_mass[p.b], m.body_inertia[p.b] = ball.mass, np.full(3, ball.inertia)
        m.geom_friction[p.g] = [ball.mu_s, ball.spin, ball.roll]
        w = CONTACT_W
        m.geom_solref[p.g] = [-w * w, -2 * damping_ratio(ball.restitution) * w]
        m.geom_condim[p.g] = impact.CONDIM
        unpark(m, ball)
        self.tab[e] = p.row
        self.Bc[e], self.HB[e] = consts(m, ball, self.box[name])
        h = self.hits[e]
        h[:] = 0.0
        h[:4] = CONTACT_W, 0.0, np.inf, 1.0
        self.cur[e] = p
        mujoco.mj_forward(m, d)
        return p

    def set_state(self, e: int, qpos: np.ndarray, qvel: np.ndarray) -> None:
        p = self.cur[e]
        assert p is not None
        p.d.qpos[:], p.d.qvel[:] = qpos, qvel
        mujoco.mj_forward(p.m, p.d)

    def step(self, ns: int, U: np.ndarray, st: np.ndarray) -> np.ndarray:
        """`ns` MuJoCo steps of every env on actuator inputs U (B, ns, ≥ 12)."""
        return advance(self.tab, ns, U, self.hits, self.Bc, self.HB, self.center, self.span, st, self.fb)

    def state(self, e: int) -> tuple[np.ndarray, np.ndarray]:
        p = self.cur[e]
        assert p is not None
        return p.d.qpos, p.d.qvel
