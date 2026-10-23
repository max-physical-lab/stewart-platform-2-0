"""The residual family (config `action: "res"`): phase 1's Balancer streams its LQR command every host tick and the
actor adds a residual to it, with full authority (Silver et al. 2018, Residual Policy Learning; Johannink et al. 2019).

Per host tick (800 Hz, the Balancer's own rate, on the env's filter estimate exactly as the host's Balance mode runs it):
    u = clip(Balancer(t, estimate) / box, −1, 1)      the LQR's pose after its own slew, braking and cap rules
    setpoint = clip(u + r(t)·RES_SCALE, −1, 1)·box     the shield: the box, nothing of the LQR's limits
r(t) the actor's residual a ∈ [−1, 1]⁶ (boxes / RES_SCALE), held per policy step ("foh": ramped over its ticks).
RES_SCALE = 2 boxes: from any u in the box every box pose is one action away (tests/test_rl_residual.py; 1 box would
not reach the far side). The shield charges the reward what it cut of u + r·RES_SCALE, per tick (u's own clip is the
LQR's: not the actor's). a = 0 is the LQR exactly (a zero-initialised head starts there: rl/train.py, critic warm-up
rl/overlap.py). The actor also sees u (its last tick's) and the Balancer's tilt rate w/w_cap (rl/obs.py `aux`).

docs/rl.md, the decoupling decision (2026-10-22): the LQR in the loop is allowed for this arm, a candidate, not only a
yardstick. `RLResidual` is the host's side: the same Balancer (python), the same composition, parity per tick.
"""

from __future__ import annotations

import math

import numba
import numpy as np

from balance.ctlkernel import executed, step, tilt_pose
from balance.estimator import G_MM
from balance.kinkernel import DEG
from source.jitcache import fresh

from .kernels import RING, ball_accel
from .kf import correct, predict
from .policy import RLPose, expo
from .region import ROOT, box as region_box, disk_in, frame, setpoint, shape, unit

fresh(__file__)

RES_SCALE = 2.0  # boxes at full residual: from any u in the box, every box pose (2 = the box's width over its half)
# the families (rl/env.py `action`): the Balancer + residual through the box shield; the same with anti-windup (ControlSpec
# antiwindup: its tilt state follows the clipped setpoint); the host's Balance mode as it runs today (its tilt under the
# cone certified at home, no box: the host's per-tick wall gate is its shield), a yardstick that takes no residual
RES_FAMILIES = ("res", "res_aw", "cone")
MODE = {"res": 0, "res_aw": 1, "cone": 2}  # res_ticks: clip to the box; clip + anti-windup; no clip


def balancer(law: dict, family: str = "res"):
    """The deployed Balancer (balance/control.py, its default ControlSpec) for the law's ball, about its pivot (the
    benchmark's LQR, rl/baselines.py, the same); "res_aw" with anti-windup, "cone" with the host's tilt cap (cone_cap)."""
    from dataclasses import replace

    from balance.ball import BALLS
    from balance.control import Balancer, ControlSpec

    b = BALLS[law["ball"]]
    c = np.array([0.0, 0.0, float(law["plate"]["top"]) + (1 + b.k) * b.radius * 1e3])
    spec = ControlSpec()
    if family == "res_aw":
        spec = replace(spec, antiwindup=True)
    elif family == "cone":
        spec = replace(spec, tilt_max=cone_cap(law["ball"], float(c[2]), spec.tilt_max))
    return Balancer(b.k, c, spec)


def cone_cap(ball: str, pivot: float, tilt_max: float) -> float:
    """The tilt cap the host's Balance mode runs (host/live.py): min(tilt_max, the cone certified at home about the
    ball's pivot, motion_space.json home.balance; balance/plant.py tilt_cap's record, refused for another pivot)."""
    import json

    rec = json.loads((ROOT / "web" / "assets" / "motion_space.json").read_text())["home"]["balance"]["balls"][ball]
    if abs(rec["pivot"] - pivot) > 1e-3:
        raise RuntimeError(f"{ball}: cone certified about a pivot {rec['pivot']:.4f} mm, the law's is {pivot:.4f}: npm run space")
    return min(tilt_max, float(rec["cap"]))


def ctl_row(bal) -> np.ndarray:
    """res_ticks's ctl row of a Balancer: a_cap, w_cap, i_band, i_speed, i_dwell, guard, allow, lift, s_min, tilt_max, level."""
    s = bal.spec
    return np.array([bal.a_cap, bal.w_cap, s.i_band, s.i_speed, s.i_dwell, s.guard, s.allow, s.lift, s.s_min, s.tilt_max,
                     s.level], float)


def compose(u: np.ndarray, r: np.ndarray, scale: float = RES_SCALE) -> np.ndarray:
    """The setpoint (boxes): the LQR's u (boxes, in the box) plus the residual r, shield-clipped."""
    return np.clip(u + r * scale, -1.0, 1.0)


@numba.njit(cache=True, inline="always")
def _shift(roll, pitch, yaw, c, k):
    """Component k of (I − R)·c, R = Rz(yaw)·Ry(pitch)·Rx(roll) of deg (rl/region.py shift)."""
    r, p, y = roll * DEG, pitch * DEG, yaw * DEG
    cr, sr, cp, sp, cy, sy = math.cos(r), math.sin(r), math.cos(p), math.sin(p), math.cos(y), math.sin(y)
    if k == 0:
        return c[0] - (cy * cp * c[0] + (cy * sp * sr - sy * cr) * c[1] + (cy * sp * cr + sy * sr) * c[2])
    if k == 1:
        return c[1] - (sy * cp * c[0] + (sy * sp * sr + cy * cr) * c[1] + (sy * sp * cr - cy * sr) * c[2])
    return c[2] - (-sp * c[0] + cp * sr * c[1] + cp * cr * c[2])


@numba.njit(cache=True, inline="always")
def _radial(v):
    """v's (roll, pitch) (boxes) scaled into the unit disk (rl/shape.py disk_in)."""
    n = math.hypot(v[3], v[4])
    if n > 1.0:
        g = 1.0 / n
        v[3] *= g
        v[4] *= g


@numba.njit(cache=True, parallel=True, nogil=True)
def res_ticks(r0, r1, box, base, tick0, per, tick, k, kf_lag, expd, ring, fq, fn, hist, K, ref, c, ctl, st, nx, pose, last,
              u, charge, log, kfa, mode, fc, disk, sp):
    """rl/kernels.py pose_ticks with the Balancer in the tick: frames in, the filter advanced, then the Balancer
    (balance/ctlkernel.py step; without an estimate control.py `_call_py`'s level-off) on the estimate, the setpoint
    clip(u + r·RES_SCALE) into ring (r from r0 to r1 over the step). st (B, 7): a, ie, w, hold; last: its clock (nan:
    unset, dt 0). K (B, 4), ctl (B, 11): each env's gains and caps (rl/gain.py tunes them). u: each env's last tick's u (boxes); charge: the
    shield's cut per tick, averaged; log (B, per, 7): the estimate it used (ok, pos, vel, bias). mode (MODE): 0 the box
    clips u and the setpoint; 1 also anti-windup (the Balancer's tilt state set to the tilt of its own command u as the
    box clipped it, not the composed setpoint's: the residual stays additive, Silver et al. 2018; balance/ctlkernel.py
    executed); 2 no clip (the host's Balance mode). fc (3,): the region's pivot (rl/region.py frame;
    0: the pose frame): u and the setpoint are in its coordinates. disk: the region's tilt pair is a disk (rl/shape.py):
    u's and the setpoint's (roll, pitch) scaled into the unit disk after the per-axis clip (modes 0, 1; rl/shape.py
    disk_in, the same arithmetic); sp (B, 6): each env's setpoint scratch (boxes)."""
    B, H = r1.shape[0], hist.shape[1]
    x, ok = kfa[0], kfa[3]
    for e in numba.prange(B):
        a_cap, w_cap, i_band, i_speed, i_dwell, guard = ctl[e, 0], ctl[e, 1], ctl[e, 2], ctl[e, 3], ctl[e, 4], ctl[e, 5]
        allow, lift, s_min, tilt_max, level = ctl[e, 6], ctl[e, 7], ctl[e, 8], ctl[e, 9], ctl[e, 10]
        charge[e] = 0.0
        for j in range(per):
            ti = tick0[e] + j
            t = ti * tick
            m = 0
            for q in range(fn[e]):
                if fq[e, q, 1] <= t + 1e-12:
                    correct(e, fq[e, q, 0], fq[e, q, 2], fq[e, q, 3], *kfa)
                    for h in range(H - 1):
                        hist[e, h] = hist[e, h + 1]
                    hist[e, H - 1] = fq[e, q]
                    m += 1
                else:
                    break
            for q in range(m, fn[e]):
                fq[e, q - m] = fq[e, q]
            fn[e] -= m
            dt = t - kfa[2][e]
            a0, a1 = ball_accel(expd[e, 0], expd[e, 1], k)
            predict(e, t, a0, a1, *kfa)
            if kf_lag > 0 and dt > 0:
                g = 1 - math.exp(-dt / kf_lag)
                prev = ring[e, (ti - 1) % RING]
                expd[e, 0] += (prev[3] - expd[e, 0]) * g
                expd[e, 1] += (prev[4] - expd[e, 1]) * g
            bdt = 0.0 if math.isnan(last[e]) else t - last[e]
            last[e] = t
            if ok[e]:
                step(K[e], ref, x[e, :, 0], x[e, :, 1], x[e, :, 2], st[e, 0:2], st[e, 2:4], st[e, 4:6], st[e, 6], bdt, k, a_cap,
                     w_cap, i_band, i_speed, i_dwell, guard, allow, lift, s_min, tilt_max, c, nx[e, 0:2], nx[e, 2:4],
                     nx[e, 4:6], nx[e, 6:7], pose[e])
                for i in range(7):
                    st[e, i] = nx[e, i]
            else:
                if st[e, 0] != 0 or st[e, 1] != 0 or st[e, 2] != 0 or st[e, 3] != 0:  # nothing to balance: level, gently
                    n = math.hypot(st[e, 0], st[e, 1])
                    if n > 0:
                        f = 1 - G_MM / (1 + k) * level * DEG * bdt / n
                        f = f if f > 0.0 else 0.0
                        st[e, 0], st[e, 1] = st[e, 0] * f, st[e, 1] * f
                    for i in range(2, 7):
                        st[e, i] = 0.0
                tilt_pose(st[e, 0], st[e, 1], k, tilt_max, c, pose[e])
            log[e, j, 0] = 1.0 if ok[e] else 0.0
            for i in range(2):
                log[e, j, 1 + i], log[e, j, 3 + i], log[e, j, 5 + i] = x[e, i, 0], x[e, i, 1], x[e, i, 2]
            f = (j + 1) / per
            ex_r, ex_p, ex_y, aw_r, aw_p = 0.0, 0.0, 0.0, 0.0, 0.0
            piv = fc[0] != 0.0 or fc[1] != 0.0 or fc[2] != 0.0
            for i in range(6):
                pi = pose[e, i] - _shift(pose[e, 3], pose[e, 4], pose[e, 5], fc, i) if piv and i < 3 else pose[e, i]
                ui = pi / box[i] if box[i] > 0 else 0.0
                if mode != 2:
                    ui = -1.0 if ui < -1.0 else (1.0 if ui > 1.0 else ui)
                u[e, i] = ui
            if disk and mode != 2:
                _radial(u[e])
            for i in range(6):
                want = u[e, i] + (r0[e, i] + (r1[e, i] - r0[e, i]) * f) * RES_SCALE
                sp[e, i] = want if mode == 2 else (-1.0 if want < -1.0 else (1.0 if want > 1.0 else want))
                if not disk:
                    charge[e] += abs(want - sp[e, i]) / per
            if disk and mode != 2:
                _radial(sp[e])
            for i in range(6):
                if disk:  # the cut, per axis, after the disk's (the box's: summed above, in the same order as before)
                    charge[e] += abs(u[e, i] + (r0[e, i] + (r1[e, i] - r0[e, i]) * f) * RES_SCALE - sp[e, i]) / per
                ring[e, ti % RING, i] = base[i] + sp[e, i] * box[i]
            ex_r, aw_r = sp[e, 3] * box[3], u[e, 3] * box[3]
            ex_p, aw_p = sp[e, 4] * box[4], u[e, 4] * box[4]
            ex_y = sp[e, 5] * box[5]
            if piv:  # the setpoint's translation in the pose frame: + (I − R)·c at its rotation
                for i in range(3):
                    ring[e, ti % RING, i] += _shift(ex_r, ex_p, ex_y, fc, i)
            if mode == 1 and ok[e]:  # the LQR's own command as the box let it through (the residual is not its state)
                executed(st[e, 0:2], st[e, 4:6], aw_r, aw_p, k)
        if kf_lag <= 0:
            last_sp = ring[e, (tick0[e] + per - 1) % RING]
            expd[e, 0], expd[e, 1] = last_sp[3], last_sp[4]


class Residual:
    """The env's side (rl/env.py, action "res"): the Balancer's state per env and the step's ticks."""

    def __init__(self, env):
        bal = balancer(env.law, env.action)
        self.mode, self.fc, self.disk = MODE[env.action], np.array(frame()), shape() == "disk"
        self.env, self.ref, self.c, self.w_cap = env, bal.r, bal.c, bal.w_cap
        B = env.num_envs
        self.ctl = np.tile(ctl_row(bal), (B, 1))  # per env (rl/gain.py sets the caps per env)
        self.K = np.tile(bal.K, (B, 1))  # the LQR's in every env (rl/gain.py sets its own per env)
        self.st, self.nx, self.pose, self.last = np.zeros((B, 7)), np.zeros((B, 7)), np.zeros((B, 6)), np.full(B, np.nan)
        self.r, self.u, self.charge, self.log = np.zeros((B, 6)), np.zeros((B, 6)), np.zeros(B), np.zeros((B, env.per, 7))
        self.sp = np.zeros((B, 6))

    def reset(self, idx) -> None:
        self.st[idx], self.last[idx], self.r[idx], self.u[idx] = 0.0, np.nan, 0.0, 0.0

    def ticks(self, a: np.ndarray) -> np.ndarray:
        """The step's ticks for the residual a (B, 6) (shield-clipped to ±1, expo applied): the shield's charge (B,)."""
        e = self.env
        if self.mode == 2 and np.any(a):
            raise ValueError("cone: the host's Balance mode, a yardstick: it takes no residual")
        a = np.ascontiguousarray(a, float)
        res_ticks(self.r if e.foh else a, a, e.box, e.base, e.tick0, e.per, e.tick, float(e.ball.k), float(e.law["kf_lag"]),
                  e.expd, e.ring, e.fq, e.fn, e.hist, self.K, self.ref, self.c, self.ctl, self.st, self.nx, self.pose,
                  self.last, self.u, self.charge, self.log, e.kf.args(), self.mode, self.fc, self.disk, self.sp)
        self.r = a.copy()
        return self.charge.copy()

    def aux(self, idx) -> np.ndarray:
        """(k, 12) the actor's extra view: u (boxes), the Balancer's w / w_cap, zeros."""
        out = np.zeros((len(idx), 12))
        out[:, :6], out[:, 6:8] = self.u[idx], self.st[idx, 4:6] / self.w_cap
        return out


class RLResidual(RLPose):
    """The host's residual actor: the Balancer every tick on the host's estimate, the actor's residual on top
    (rl/env.py's composition, tests/test_rl_residual.py parity per tick)."""

    FAMILIES = ("res", "res_aw")

    def __init__(self, actor, rate: float, law: dict):
        self.bal = balancer(law, actor.action)
        super().__init__(actor, rate, law)

    def reset(self, t: float | None = None) -> None:
        super().reset(t)
        self.bal.reset()  # its clock from its first call (dt 0), as the env's
        self.u, self.r0, self.r1 = np.zeros(6), np.zeros(6), np.zeros(6)

    def aux(self) -> np.ndarray:
        out = np.zeros(12)
        out[:6], out[6:8] = self.u, self.bal.w / self.bal.w_cap
        return out

    def __call__(self, t: float, est: dict) -> np.ndarray:
        j = self.count % self.per
        if j == 0:  # the actor sees the last tick's u (the env's step ends on it), then the Balancer takes this tick
            a = expo(self.actor(self.obs(t, est).astype(np.float64))[0], self.actor.expo)
            self.acts[:-1], self.acts[-1] = self.acts[1:], a
            self.r0, self.r1 = (self.r1 if self.actor.hold == "foh" else a), a
        self.u = disk_in(np.clip(unit(self.bal(t, est)), -1.0, 1.0))  # res_ticks's u (a disk's: scaled into it)
        self.target = setpoint(compose(self.u, self.r0 + (self.r1 - self.r0) * ((j + 1) / self.per)))
        if est["ok"]:  # anti-windup (res_aw; a no-op otherwise): its own command's tilt as the box let it through
            b = region_box()
            self.bal.executed(self.u[3] * b[3], self.u[4] * b[4])
        self.count += 1
        return self.target
