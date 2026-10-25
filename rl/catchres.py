"""Arm R of G2: the hand-coded Catch (catching/steer.py, the live host's) in the loop, the actor adding a residual to it.

Per host tick (800 Hz, the planner's own rate) each env's planner gets the frames that have reached the host and gives its pose
p(t) (rl/catchplan.py: SteerCatch on a books-only Host, Balance behind it); the setpoint is p(t) + d(t) through the policy's shield
(catching/shield.py, every tick). The planner's books keep its own poses (it decodes frames through the plate it commanded, as in the
plant, where nothing moves its poses): booking the shielded setpoint instead cost the bare planner 6 points on G1's draws (18.8 vs
25.0 %, 112 paired; its own books: 25.0, +3 −3 against the 800 Hz gate run), the shield's clips read back as level error. d is the
residual, held by the actor's rate action as the pure arm's setpoint is (rl/catchenv.py "rate"): d += a·RATE/hz·SPAN per step,
first-order hold over the step's ticks, within ±RES·SPAN (full authority: from any planner pose every pose of the stroke is one
residual away), and wound back to what the shield let through of it (anti-windup: shield(p + d) − shield(p), so the shield's
clip of the planner's own pose is never carried as a residual). a = 0 is the planner exactly (a zero-initialised
head starts there: Silver et al. 2018 / Johannink et al. 2019; rl/residual.py's precedent on the LQR), the shield aside: where the
planner's pose is past the shield's continuous cap (catching/shieldkern.py cap_under, conservative against the table it plans to) the
shield moves it (the shield tax, rl/catchfid.py --shielded).
Once the planner has handed the ball to its Balance (catch.handed), d eases to 0 over EASE s (smoothstep) and the action is
ignored: the host does the same (rl/catchmode.py), the residual is Catch's, not Balance's.
Actor observation: rl/catchobs.py's, then AUX = 12: the planner's pose at the step's last tick (off WAIT, / SPAN) and d / SPAN.
The planner is per-env Python (~0.5 ms a tick): this arm runs its envs in worker processes (rl/catchpool.py).
"""

from __future__ import annotations

import copy
import json

import numpy as np

from balance.sensor import Frame
from host.catchspec import CatchSpec

from . import catchobs as O, law as L
from .catchenv import RATE, SPAN, CatchEnv
from .catchthrow import BALLS

RES = 2.0  # SPANs: the residual's reach
EASE = 0.1  # s: d to 0 after the hand-off
TAU = 0.05  # s: the "ema" residual's time constant
FAMILIES = ("rate", "ema")


def next_d(d: np.ndarray, a: np.ndarray, family: str, hz: float) -> np.ndarray:
    """The residual held after action a (SPAN units scaled to mm, deg). "rate": d += a·RATE/hz·SPAN, within ±RES·SPAN (an integrator:
    a mean bias in a grows d without bound until the clip); "ema": d relaxes toward a·RES·SPAN with time constant TAU (a = 0 pulls d
    back to the planner; the exploration's noise is low-passed, not integrated)."""
    if family == "rate":
        return np.clip(d + a * (RATE / hz) * SPAN, -RES * SPAN, RES * SPAN)
    if family == "ema":
        al = np.exp(-1.0 / (hz * TAU))
        return al * d + (1.0 - al) * a * RES * SPAN
    raise ValueError(f"residual family {family!r}: one of {FAMILIES}")
AUX = 12


class Planners:
    """One SteerCatch (rl/catchplan.py build) per env, rebuilt per episode from a pre-rolled copy per ball (deepcopy)."""

    def __init__(self, n: int, plate_top: float, spec: CatchSpec = CatchSpec()):
        from catching.plan import warm as plan_warm

        plan_warm()
        self.rig = json.loads((L.ASSETS / "rig.json").read_text())
        self.top, self.spec, self.rate = plate_top, spec, 800.0
        self.tmpl: dict = {}
        self.slots: list = [None] * n
        self.sent = np.zeros(n)  # stamp of the last frame delivered, per env
        self.handed = np.full(n, np.inf)  # env time of the hand-off (inf: not yet)

    def _template(self, ball: str):
        if ball not in self.tmpl:
            from catching.trial import WARMUP

            from .catchplan import build

            catch, host = build(ball, self.rig, self.top, self.spec)
            t, dt = -(self.spec.rise + WARMUP), 1.0 / self.rate
            while t < -1e-9:  # the rise to the wait pose and the wait, before the release (env time < 0)
                host.t = t
                host.setpoint = np.asarray(catch.pose(t, host), float).copy()
                host._keep(t)
                t += dt
            self.tmpl[ball] = (catch, host, {id(self.rig): self.rig, id(catch.cam): catch.cam})
        return self.tmpl[ball]

    def reset(self, i: int, ball: str) -> None:
        catch, host, keep = self._template(ball)
        self.slots[i] = copy.deepcopy((catch, host), dict(keep))
        self.sent[i], self.handed[i] = 0.0, np.inf

    def pose(self, i: int, t: float, fq: np.ndarray, fn: int) -> np.ndarray:
        """Env i's planner at env time t: the frames due by t delivered (in order), then its pose (mm, deg)."""
        catch, host = self.slots[i]
        host.t = t
        for q in range(fn):
            f = fq[q]
            if f[1] <= t + 1e-12 and f[0] > self.sent[i]:
                self.sent[i] = f[0]
                host.frame(Frame(float(f[0]), float(f[1]), np.array([f[2], f[3]]), np.zeros(2), d_px=float(f[4])))
        p = np.asarray(catch.pose(t, host), float)
        if catch.handed is not None and not np.isfinite(self.handed[i]):
            self.handed[i] = t
        return p

    def sent_pose(self, i: int, t: float, pose: np.ndarray) -> None:
        _, host = self.slots[i]
        host.setpoint = np.array(pose, float)
        host._keep(t)


def _ease(s: np.ndarray) -> np.ndarray:
    """1 → 0 over EASE s after the hand-off (smoothstep), 1 before it."""
    u = np.clip(s / EASE, 0.0, 1.0)
    return 1.0 - u * u * (3 - 2 * u)


class ResEnv(CatchEnv):
    """CatchEnv with the planner in the loop and a residual action (the module doc). Its observation is CatchEnv's with AUX appended
    to the actor's part (the critic's follows)."""

    def __init__(self, num_envs: int = 16, imitate: bool = False, res: str = "rate", **kw):
        """imitate: the planner labels every step a* = (p − u)/(RATE/hz·SPAN) clipped (the pure arm's rate action toward its next pose),
        its books its own poses (rl/catchplan.py, G1's), info["label"] has a*; an env whose action row is NaN executes a* (the plate
        follows the planner: arm B's demonstrations, and how well that action family can follow it at all, the BC ceiling), a finite
        row executes itself (DAgger: the student drives, the planner labels the states it visits; rl/catchbc.py)."""
        kw.setdefault("action", "rate")
        super().__init__(num_envs=num_envs, **kw)
        self.imitate, self.res = imitate, res
        import gymnasium as gym

        self.n_actor = O.ACTOR + AUX
        self.plan = Planners(num_envs, self.top)
        self.d, self.p_last = np.zeros((num_envs, 6)), np.tile(self.wait, (num_envs, 1))
        self.single_observation_space = gym.spaces.Box(-np.inf, np.inf, (O.ACTOR + AUX + O.CRITIC,), np.float32)
        self.observation_space = gym.vector.utils.batch_space(self.single_observation_space, num_envs)

    def _reset_envs(self, idx, truths=None, draws=None) -> None:
        super()._reset_envs(idx, truths, draws)
        if hasattr(self, "plan"):  # (CatchEnv.__init__ builds no episode; reset does)
            for e in np.asarray(idx).tolist():
                self.plan.reset(e, BALLS[self.ball[e]])
            self.d[idx], self.p_last[idx] = 0.0, self.wait

    def step(self, actions):
        raw = np.asarray(actions, float)
        if self.imitate:
            return self._imitate(raw)
        if not np.isfinite(raw).all():
            raise ValueError(f"non-finite actions in envs {np.flatnonzero(~np.isfinite(raw).all(1)).tolist()}")
        a = np.clip(raw, -1.0, 1.0)
        B, per = self.num_envs, self.per
        d0 = self.d
        d1 = next_d(d0, a, self.res, self.hz)
        seq, p = np.empty((B, per, 6)), np.empty((B, 6))
        for j in range(per):
            t = (self.tick0 + j) * self.tick
            for e in range(B):
                p[e] = self.plan.pose(e, float(t[e]), self.fq[e], int(self.fn[e]))
            w = _ease(t - self.plan.handed)[:, None]
            seq[:, j] = self.shield.project(p + w * (d0 + (d1 - d0) * ((j + 1) / per)))[0]
            for e in range(B):
                self.plan.sent_pose(e, float(t[e]), p[e])
        self.p_last = p.copy()
        self.d = seq[:, -1] - self.shield.project(p)[0]  # what the shield let through of d (anti-windup: not of the planner's own clip);
        # after the hand-off the eased residual
        return self.step_pose(seq[:, -1], a, seq=seq)

    def _imitate(self, raw: np.ndarray):
        p = np.empty((self.num_envs, 6))
        for j in range(self.per):
            t = (self.tick0 + j) * self.tick
            for e in range(self.num_envs):
                p[e] = self.plan.pose(e, float(t[e]), self.fq[e], int(self.fn[e]))
                self.plan.sent_pose(e, float(t[e]), p[e])
        self.p_last = p.copy()
        label = np.clip((p - self.u) / ((RATE / self.hz) * SPAN), -1.0, 1.0)
        label[:, 5] = 0.0  # yaw locked
        expert = ~np.isfinite(raw).all(1)
        out = CatchEnv.step(self, np.where(expert[:, None], label, np.nan_to_num(raw)))
        out[4]["label"] = label
        return out

    def _obs(self, idx, pos=None) -> np.ndarray:
        idx = np.asarray(idx)
        o = super()._obs(idx, pos)
        aux = np.concatenate([(self.p_last[idx] - self.wait) / SPAN, self.d[idx] / SPAN], 1).astype(np.float32)
        return np.concatenate([o[:, :O.ACTOR], aux, o[:, O.ACTOR:]], 1)
