"""The hybrid BPTT's backward model (Song, Kim, Scaramuzza, CoRL 2024: the real env forward, a differentiable surrogate
backward): one policy step of the residual family in torch, evaluated at the real env's state (re-aligned every step:
`align` keeps the surrogate's gradient and the real value).

- the residual's ticks: the env's setpoints (rl/residual.py res_ticks: clip(u + r·RES_SCALE), r ramped r0 → a over
  the step) linearized at the real ones: ring_j + box·m_j·RES_SCALE·((1 − f_j)·Δr0 + f_j·Δa), m_j = the tick's
  setpoint inside the box (the clip passes it), f_j = (j + 1)/per;
- the Balancer every tick (rl/hybrid/balancer.py, the kernel ported): its value fed the real filter's estimate
  (res.log), its gradient through rl/hybrid/estimator.py (the belief-frame reads, the latency, the filter's
  prediction): the LQR's reaction to what the residual did to the ball and to the host's belief of the plate; u's
  own box clip passes no gradient, ticks without an estimate (the level-off) none;
- the drive: rl/drivekern.py drive with rl/cascade.py drive_step, ported exactly (each crank's F5 target the ring
  `delay` earlier, the cascade's speed cap and ceiling: a saturated drive passes no gradient, as the machine);
- the plate: x = base + Jx·q (the MuJoCo tracker's lag ẍ/ω_t² left out);
- the ball (world velocity V, spin ω, horizontal): the twin's contact is not rolling without slip but slip
  relaxation, friction −m·u/τ on the contact's slip u = V − r_b·(ω_y, −ω_x) − (the plate's surface velocity there),
  τ = TAU_SLIP (measured on the env: the spin's response to u matches τ 40 ms, ±3 %; the ball slips 39 mm/s RMS):
  V̇ = g·(sin ψ, −sin φ) − u/τ, ω̇ = (−u_y, u_x)/(τ·k·r_b); the disturbance's force exogenous; xy (plate frame)
  = X − p − z_c·(ψ, −φ), z_c = top + r_b (small angles).
Units: crank rad, pose mm and deg (the ring's), the ball's plate-frame xy mm and mm/s."""

from __future__ import annotations

import numpy as np
import torch as th

from ..drivekern import INNER, RING
from ..model import POSE_OF_JOINT, SI
from ..region import box, frame
from ..residual import RES_SCALE
from . import balancer as bal
from .estimator import Estimate

G = 9.80665
TAU_SLIP = 0.040  # s: the ball's slip relaxation in the twin's contact (hyb/slip.py fit)
D = 8  # ring ticks before the step the drive may still read (its delay ≤ D ticks; the belief's lag too)
NH = 64  # ticks of the estimate's histories (≥ the latency + a frame: 40 + 8 ms at most, rl/dr.py)


def _t(x) -> th.Tensor:
    return th.tensor(np.asarray(x, float), dtype=th.float64)


class Surrogate:
    def __init__(self, env):
        if np.any(frame()):
            raise NotImplementedError("the pivot frame's (I − R)·c in the ticks: box A (the pose frame) only")
        c, ds = env.c, env.ep.drive
        self.per, self.sub, self.tick = env.per, env.sub, env.tick
        self.kp, self.kv = _t(c["kp"] * ds[:, 0])[:, None], _t(c["kv"] * ds[:, 1])[:, None]
        self.amax = _t(c["amax"] * ds[:, 2])[:, None]
        self.acc, self.brk = _t(np.outer(ds[:, 2], c["acc_t"])), _t(np.outer(ds[:, 2], c["brk_t"]))
        self.minv = _t(c["minv"][None] / ds[:, 3, None, None])
        self.vcap, self.dw, self.n, self.j0 = float(c["vcap"]), float(c["dw"]), float(c["n_gear"]), float(c["j0"])
        self.g = _t(c["g"])
        self.jq, self.jx, self.si = _t(env.jq), _t(env.jx), _t(SI)
        self.base, self.box = _t(env.base), _t(box())
        off = np.zeros((env.num_envs, 6))
        off[:, 3:5] = env.ep.level
        self.off = _t(off)
        self.delay = np.asarray(env.delays, float)
        self.k = _t(env.kball)[:, None]
        self.rb, self.top, self.zc = env.rb * 1e-3, env.top * 1e-3, (env.top + env.rb) * 1e-3  # m
        self.cxy = _t(env.center[:2]) * 1e-3
        self.f = _t((np.arange(self.per) + 1) / self.per)[None, :, None]
        res = env.res
        self.est = Estimate(env, NH)
        self.K, self.ctl, self.c, self.ref = _t(res.K), _t(res.ctl), _t(res.c), _t(res.ref)
        self.kb = _t(np.full(env.num_envs, env.ball.k))[:, None]  # the Balancer's k (its law's ball, not the DR draw)

    # -- the real env's side -------------------------------------------------------------------------------
    def capture(self, env) -> dict:
        """Before a step: the state the surrogate starts from (values)."""
        B = env.num_envs
        t0 = env.tick0.copy()
        tail = env.ring[np.arange(B)[:, None], (t0[:, None] + np.arange(-D, 0)) % RING]
        xy, _ = env._truth(np.arange(B))
        X, V, w = self.ball(env)
        return {"q": env.q.copy(), "qd": env.qd.copy(), "tail": tail, "r0": env.res.r.copy(), "xy": xy, "tick0": t0,
                "X": X, "V": V, "w": w, "st": env.res.st.copy(), "expd": env.expd.copy(), "zh": np.zeros((B, NH, 2)), "ah": np.zeros((B, NH, 2)),
                "est": env.res.log[:, -1, 1:5].copy(), "pmj": self.plate(env)}

    def plate(self, env) -> np.ndarray:
        """The MuJoCo plate's x, y (mm), roll, pitch (deg): the gate's block against the drive's pose."""
        pose = np.empty((env.num_envs, 6))
        pose[:, POSE_OF_JOINT] = env.S[:, 1:7] / SI[POSE_OF_JOINT]
        return pose[:, [0, 1, 3, 4]]

    def ball(self, env) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """The ball's world xy (m), its velocity (m/s) and horizontal spin (rad/s, world: MuJoCo's free joint holds
        it in the body frame)."""
        from scipy.spatial.transform import Rotation

        nq = env.models[0].nq
        S = env.S
        w = Rotation.from_quat(S[:, [11, 12, 13, 10]]).apply(S[:, 10 + nq:13 + nq])
        return S[:, 7:9].copy(), S[:, 7 + nq:9 + nq].copy(), w[:, :2]

    def exo(self, env, pre: dict) -> dict:
        """After the real step: its setpoints (pose), where the clip passes the residual, each substep's ring tick."""
        B, per, ns = env.num_envs, self.per, self.per * self.sub
        rows = np.arange(B)[:, None]
        ring = env.ring[rows, (pre["tick0"][:, None] + np.arange(per)) % RING]
        bx = box()
        u = (ring - env.base) / np.where(bx > 0, bx, np.inf)
        m = (np.abs(u) < 1 - 1e-12) & (bx > 0)
        t = pre["tick0"][:, None, None] * self.tick + np.arange(ns)[None, :, None] * (self.tick / self.sub)
        i = np.floor((t - self.delay[:, None, :]) / self.tick + 1e-9).astype(np.int64) - pre["tick0"][:, None, None] + D
        if i.min() < 0:
            raise ValueError(f"a delay longer than D = {D} ticks")
        return {"ring": ring, "m": m.astype(float), "idx": i, "log": env.res.log.copy()}

    # -- the differentiable step -----------------------------------------------------------------------------
    def ceiling(self, a: th.Tensor, om: th.Tensor) -> th.Tensor:
        x = om.abs() / self.dw
        last = self.acc.shape[1] - 1
        i = x.detach().floor().clamp(max=last - 1).long()
        fr = x - i
        lo = th.where(a * om > 0, self.acc.gather(1, i), self.brk.gather(1, i))
        hi = th.where(a * om > 0, self.acc.gather(1, i + 1), self.brk.gather(1, i + 1))
        tail = th.where(a * om > 0, self.acc[:, last:], self.brk[:, last:]) * last / x.clamp_min(1e-12)
        return th.minimum(self.amax, th.where(x >= last, tail, lo + fr * (hi - lo)))

    def step(self, s: dict, a: th.Tensor, x: dict) -> dict:
        """s: q, qd (B, 6), tail (B, D, 6), r0 (B, 6), xy, v (B, 2), st (B, 7), expd (B, 2), zh, ah (B, NH, 2); a (B, 6)
        the residual; x: exo's (numpy)."""
        m, lg = _t(x["m"]), _t(x["log"])
        dr = self.f * (a - a.detach())[:, None] + (1 - self.f) * (s["r0"] - s["r0"].detach())[:, None]
        st, expd, zh, ah = s["st"], s["expd"], s["zh"], s["ah"]
        ba, ie, w, hold = st[:, 0:2], st[:, 2:4], st[:, 4:6], st[:, 6:7]
        ph = {k: s[k] for k in ("q", "qd", "X", "V", "w")}
        full = [s["tail"][:, i] for i in range(D)]
        for j in range(self.per):
            ah = th.cat([self.est.accel(expd)[:, None], ah[:, :-1]], 1)  # the filter's predict, then expd on
            expd = expd + (full[-1][:, 3:5] - expd) * self.est.g
            gp, gv = self.est.read(zh, ah)
            pos, vel = lg[:, j, 1:3] + (gp - gp.detach()), lg[:, j, 3:5] + (gv - gv.detach())
            ok = lg[:, j, 0:1] > 0
            nb = bal.step(self.K, self.ref, pos, vel, lg[:, j, 5:7], ba, ie, w, hold, self.tick, self.kb, self.ctl)
            ba, ie, w, hold = (th.where(ok, n, o) for n, o in zip(nb, (ba, ie, w, hold)))
            u = bal.tilt_pose(ba, self.kb, self.ctl[:, 9:10], self.c) / th.where(self.box > 0, self.box, th.inf)
            du = th.where((u.detach().abs() < 1) & ok, u - u.detach(), th.zeros_like(u))
            full.append(_t(x["ring"][:, j]) + self.box * m[:, j] * (du + RES_SCALE * dr[:, j]))
            F = th.stack(full, 1)
            for ss in range(j * self.sub, (j + 1) * self.sub):
                ph = self.physics(ph, F, th.as_tensor(x["idx"][:, ss]))
            pose = (self.base * self.si + ph["q"] @ self.jx.T) / self.si
            zh = th.cat([self.est.frame(self.xy(ph), pose, full[-1 - self.est.nb])[:, None], zh[:, :-1]], 1)
        return {**ph, "tail": F[:, -D:], "r0": a.clamp(-1.0, 1.0), "st": th.cat([ba, ie, w, hold], 1), "expd": expd,
                "zh": zh, "ah": ah, "est": th.cat([pos, vel], 1), "pmj": pose[:, [0, 1, 3, 4]],
                "xy": self.xy(ph)}  # est, pmj: the gate's

    def xy(self, ph: dict) -> th.Tensor:
        """The ball's plate-frame xy (mm) from its world X and the plate's pose (small angles)."""
        pose = self.base * self.si + ph["q"] @ self.jx.T
        return (ph["X"] - self.cxy - pose[:, :2] + self.zc * th.stack([-pose[:, 4], pose[:, 3]], 1)) * 1e3

    def physics(self, ph: dict, F: th.Tensor, idx: th.Tensor) -> dict:
        """One substep: the drives on the ring ticks idx (B, 6) of F, the plate, the ball on it (slip relaxation)."""
        q, qd, X, V, w = ph["q"], ph["qd"], ph["X"], ph["V"], ph["w"]
        sp = F[th.arange(q.shape[0])[:, None], idx]  # (B, 6 cranks, 6 pose)
        r = th.diagonal(((sp + self.off[:, None] - self.base) * self.si) @ self.jq.T, dim1=1, dim2=2)
        hi = self.tick / self.sub / INNER
        kr = self.k * self.rb * TAU_SLIP
        for _ in range(INNER):
            om = self.n * qd
            wr = (self.kp * (self.n * r - self.n * q)).clamp(-self.vcap, self.vcap)
            acc = self.kv * (wr - om)
            c = self.ceiling(acc, om)
            acc = th.maximum(th.minimum(acc, c), -c)
            qdd = th.einsum("bkm,bm->bk", self.minv, self.n * self.j0 * acc - self.g)
            qd = qd + qdd * hi
            q = q + qd * hi
            pose, rate = self.base * self.si + q @ self.jx.T, qd @ self.jx.T
            vp = th.stack([rate[:, 0] + self.top * rate[:, 4], rate[:, 1] - self.top * rate[:, 3]], 1)
            u = V - self.rb * th.stack([w[:, 1], -w[:, 0]], 1) - vp
            A = G * th.stack([th.sin(pose[:, 4]), -th.sin(pose[:, 3])], 1) - u / TAU_SLIP
            w = w + th.stack([-u[:, 1], u[:, 0]], 1) / kr * hi
            V = V + A * hi
            X = X + V * hi
        return {"q": q, "qd": qd, "X": X, "V": V, "w": w}


def start(pre: dict) -> dict:
    """The surrogate's state from capture's values (leaves, no gradient)."""
    return {k: _t(pre[k]) for k in ("q", "qd", "tail", "r0", "xy", "X", "V", "w", "st", "expd", "zh", "ah", "est", "pmj")}


def align(s: dict, real: dict) -> dict:
    """The real value with the surrogate's gradient (the hybrid's re-alignment); the estimate's histories keep their
    own (they carry only the gradient's path)."""
    return {k: s[k] if k in ("zh", "ah") else s[k] + (_t(real[k]) - s[k]).detach() for k in s}
