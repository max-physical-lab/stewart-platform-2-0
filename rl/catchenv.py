"""Catch as a Gymnasium vector env (G1 of the RL-native Catch track): the plate's full pose out, raw camera frames in.

Per step (POLICY_HZ; the host's ticks are 800 Hz) for the whole batch, no per-env Python: the host's ticks (rl/catchhost.py
catch_ticks: the frames in, the setpoint through the shield into the ring), the drive (rl/catchdrive.py: the SERVO42D cascade
on each crank → the plate's trajectory, plus the plant's limit meters), the physics (rl/catchphys.py: the RL model stepped
with the plant's own ball laws: balance/hit.py air and contact spring, balance/impact.py strike), the camera's frames
(expose3). Resets are vectorized where they can be.

Action: a ∈ [−1, 1]⁶, x y z roll pitch yaw (yaw locked at 0 by the shield); `action` "pose": the setpoint is WAIT + a·SPAN; "rate"
(default): the held setpoint moves at a·RATE spans a second, clipped to the stroke and projected by the shield (anti-windup), so an
exploring policy's jitter is integrated, not asked of the drives at once (`leak` toward WAIT: off, rl/catchsmoke.py). First-order hold
over the step. The shield (rl/shield.py) projects every host tick, here as at deploy. Non-finite actions raise. No rate limit, no
slew: the drive model is the limit, and its limits (saturation, following error, the speed cap) end the episode (`limits`).
Episode: the ball let go at the throw's start (rl/catchthrow.py), the plate waiting at WAIT (its hidden level error on top), EPISODE
s, or until the ball is at rest on the plate for CAPTURE_S (catching/trial.py's rest: within REST_GAP of the plate, REST_R of the
balancer's target, its speed over REST_AVG below REST_V; Catch hands off to Balance there). Reward: 1 when it ends caught (at rest;
at the time limit at rest too, or with `capture` off on the plate: the plant's `lost`), nothing else by default (`alive`, `penalty`:
ablations, rl/catchsmoke.py). A lost ball or a broken limit ends the episode (reward 0). Observation: rl/catchobs.py.
"""

from __future__ import annotations

import json
import time

import gymnasium as gym
import numpy as np
from gymnasium.vector import AutoresetMode

from balance.ball import BALLS as NOMINAL
from catching.machine import wait_z
from balance.control import ControlSpec
from catching.trial import REST_AVG, REST_GAP, REST_R, REST_V
from host.machine import RPM_MAX

from . import catchobs as O, law as L
from .cascade import constants
from .catchdrive import FL_LOAD, FL_RPM, FL_VOVER, FL_VRPM, FL_VSAT, NFL, drive
from .catchhost import FRAMES, NF, RING, camera_args, catch_ticks, expose3
from .catchphys import NS, World
from .catchthrow import BALLS, Throws
from .drivekern import frame
from .dr import DRSpec, episode, physics
from .encoder import Encoders
from .kernels import truth
from .model import POSE_OF_JOINT, SI, SUBSTEPS, ball_of, start_state
from .shield import Shield

POLICY_HZ = 100
EPISODE = 4.0  # s after the release (catching/frontier.py DURATION)
SPAN = np.array([120.0, 120.0, 63.0, 8.0, 8.0, 20.0])  # half-widths of the action about WAIT (mm, deg): the tilt's, home.tilt's 8° ceiling
# (the cone's 11.27° only at home exactly, not on the way); yaw is locked at 0 by the shield (its row kept: the action stays 6-D)
LEAK = 0.0  # 1/s: the rate action's held setpoint relaxes to WAIT with this rate (a bias b holds b·RATE/LEAK spans, not a ramp). Off: in
# rl/catchsmoke.py's ablation (stage 1, 3 seeds) a leak of 3/s collapsed PPO to 0 % in every seed it was run, a pure integrator did not (2 of 3)
RATE = 12.0  # SPANs per second at full rate action (the "rate" family): 0.12 SPAN a 100 Hz step: 14 mm, 7.6 mm, 1.35°
SMOOTH, CLIP = 2e-5, 2e-5  # (at 2e-3 the cost of a clipped step outweighs a success's 1 over a ~100-step episode: PPO learns to end it, return −0.5)  # per step: × mean(Δa²); × the shield's moves per tick (mm-equivalent, mean over the step)
CAPTURE_S = 0.1  # s the ball stays at rest (catching/trial.py REST_*: on the plate within REST_GAP, within REST_R of the balancer's
# target, its speed on the plate over the last REST_AVG below REST_V) before the episode ends there (the host then hands off to Balance)
LEVEL_SCALE = 0.0577  # the hidden level error after bring-up: montecarlo's ±1.5° × this, σ 0.05° per axis (docs/catching-frontier.md's
# throw rows, "bring-up 校準後"; docs/bringup.md §2/§7: home tilt ≤ 0.015° measured, crank zero 0.14° rms planned). At ±1.5° the planner
# itself fell from 66 to 38 % on the vh500 throws (zero residual, 128 episodes per row; every other DR axis off one at a time: within ±7)
CATCH_DR = DRSpec(level_deg=1.5 * LEVEL_SCALE)
LOST_GAP = -20.0  # mm: the ball this far under the plate's top plane is gone (off the rim, or through)


class CatchEnv(gym.vector.VectorEnv):
    metadata = {"autoreset_mode": AutoresetMode.SAME_STEP}

    def __init__(self, num_envs: int = 64, law: dict | None = None, dr: DRSpec = CATCH_DR, seed: int = 0, nthread: int = 1,
                 episode_s: float = EPISODE, throws=None, policy_hz: int = POLICY_HZ, hold: str = "foh", limits: str = "terminate", action: str = "rate",
                 shield: Shield | None = None, substeps: int = SUBSTEPS, alive: float = 0.0, leak: float = LEAK, capture: bool = True, penalty: float = 0.0, capture_r: float = REST_R):
        import numba

        self.law = lw = L.load() if law is None else law
        self.num_envs = B = num_envs
        self.rng = np.random.default_rng(seed)
        self.dr, self.throws = dr, throws or Throws()
        self.per, self.sub, self.tick = int(lw["rate"] // policy_hz), substeps, 1.0 / lw["rate"]
        if self.per * policy_hz != lw["rate"]:
            raise ValueError(f"policy_hz {policy_hz} does not divide the host rate {lw['rate']}")
        self.hz, self.foh, self.limits = policy_hz, {"zoh": False, "foh": True}[hold], limits
        if action not in ("pose", "rate"):
            raise ValueError(f"action {action!r}: pose or rate")
        self.action, self.alive, self.leak, self.capture, self.capture_r = action, alive / int(round(episode_s * policy_hz)), leak, capture, capture_r  # capture_r: the rest's radius about the target (REST_R; a pure arm hands off anywhere Balance takes it: rl/catchtrain.py)
        self.pen = penalty  # × SMOOTH and CLIP
        self.steps_max = int(round(episode_s * policy_hz))
        numba.set_num_threads(max(1, min(nthread, numba.config.NUMBA_NUM_THREADS)))  # pyright: ignore[reportPrivateImportUsage, reportAttributeAccessIssue]
        self.world = World(lw, B, balls=BALLS, substeps=substeps)
        self.draws = physics(dr, self.rng)  # the variant pool: Draw per variant (rl/dr.py)
        self.base = np.asarray(lw["base"], float)  # the drive's linearization frame
        self.wait = self.base.copy()
        self.wait[2] = wait_z()
        pl = lw["plate"]
        self.center, self.top, self.R = np.asarray(pl["center"], float), float(pl["top"]), float(pl["radius"])
        self.z0 = float(self.center[2] + self.wait[2] + self.top)  # world z of the plate top at the wait pose
        rig = json.loads((L.ASSETS / "rig.json").read_text())
        self.cam = camera_args(rig)
        self.fps = float(rig["camera"]["fps"])
        self.c = constants(lw)
        self.jq, self.jx = frame(lw)
        self.enc = Encoders(B, 1.0 / policy_hz, self.c["n_gear"], self.jx, SI)
        self.m_pose = np.asarray(lw["inertia"], float)
        sh = shield or Shield(self.wait)
        self.shield, self.sargs = sh, sh.args()
        self.jd, self.rest = np.zeros((B, 2)), np.zeros(B)
        self.target = np.asarray(ControlSpec().target, float)  # where Balance rests the ball (plate frame mm)
        self.vring = np.full((B, max(1, int(round(REST_AVG * policy_hz)))), np.inf)  # the ball's speed on the plate, the last REST_AVG of steps
        self.crit = np.zeros((B, 4))  # the episode's e, μ, e_x, Cd scale (the critic's; cached at reset)
        self.U = np.zeros((B, self.per * self.sub, 12))
        self.st = np.zeros((B, self.per * self.sub, NS))
        self.ring = np.tile(self.wait, (B, RING, 1))
        self.fq, self.fn, self.hist = np.zeros((B, FRAMES, NF)), np.zeros(B, np.int64), np.zeros((B, O.H, NF))
        self.nexp, self.tick0, self.steps = np.zeros(B), np.zeros(B, np.int64), np.zeros(B, np.int64)
        self.q, self.qd = np.zeros((B, 6)), np.zeros((B, 6))
        self.lim, self.rlast, self.ilast = np.zeros((B, NFL)), np.zeros((B, 6)), np.zeros((B, 6), np.int64)
        self.ep = episode(dr, self.rng, B, len(self.draws))
        self.delays, self.rb = np.zeros((B, 6)), np.zeros(B)
        self.ball, self.ballobj, self.th_stage, self.th_vh = np.zeros(B, np.int64), [None] * B, np.zeros(B, np.int64), np.zeros(B)
        self.sp, self.acts, self.u = np.tile(self.wait, (B, 1)), np.zeros((B, O.A, 6)), np.tile(self.wait, (B, 1))
        self.ret, self.clip = np.zeros(B), np.zeros(B)
        self.prev_pos = np.zeros((B, 3))
        self.prof: dict | None = None
        self._t = 0.0
        self.cases = None
        self.single_observation_space = gym.spaces.Box(-np.inf, np.inf, (O.ACTOR + O.CRITIC,), np.float32)
        self.single_action_space = gym.spaces.Box(-1.0, 1.0, (6,), np.float32)
        self.observation_space = gym.vector.utils.batch_space(self.single_observation_space, B)
        self.action_space = gym.vector.utils.batch_space(self.single_action_space, B)

    # -- episodes --------------------------------------------------------------------------------
    def _reset_envs(self, idx: np.ndarray, truths: list | None = None, draws: dict | None = None) -> None:
        """Envs idx restart. `truths`: each one's ball (balance/ball.py Ball: given, else drawn: rl/dr.py); `draws`:
        latency, noise_px, level (deg) per env, overriding the DR's (a benchmark's)."""
        if not len(idx):
            return
        k = len(idx)
        th = self.throws.sample(k, self.rng) if self.cases is None else self.cases.sample(k, self.rng, int(idx[0]))
        ep = episode(self.dr, self.rng, k, len(self.draws))
        for f in ("latency", "noise_px", "level", "stamp", "ddelay", "variant", "cam_bias", "drop", "drive"):
            getattr(self.ep, f)[idx] = getattr(ep, f)
        self.ep.level[idx] *= th.level[:, None]
        if draws is not None:
            for f in ("latency", "noise_px", "level"):
                getattr(self.ep, f)[idx] = draws[f]
        self.delays[idx] = np.maximum(0.0, self.c["td"] + ep.ddelay)
        self.ball[idx], self.th_stage[idx] = th.ball, th.stage
        self.th_vh[idx] = np.hypot(th.v[:, 0], th.v[:, 1])
        pose = np.tile(self.wait, (k, 1))
        pose[:, 3:5] += self.ep.level[idx]
        self.rb[idx] = 0.0
        for j, e in enumerate(idx.tolist()):
            name = BALLS[th.ball[j]]
            b = truths[j] if truths is not None else ball_of({**self.law, "ball": name}, self.draws[ep.variant[j]])
            self.ballobj[e] = b  # pyright: ignore[reportArgumentType, reportCallIssue]  # list[None] literal; holds Ball
            self.rb[e] = b.radius * 1e3
            self.crit[e] = b.restitution, b.mu, b.ex, b.cd / NOMINAL[name].cd
            self.world.put_pair(e, name, b)
        S = np.zeros((k, NS))
        for j, e in enumerate(idx.tolist()):
            lift = self.top + self.rb[e] + th.h[j]
            Sj = start_state(np.zeros(NS), 13, pose[j:j + 1], th.xy[j:j + 1], np.zeros((1, 2)), self.center, lift)[0]
            Sj[1 + 13 + 6:1 + 13 + 9] = th.v[j] * 1e-3
            S[j] = Sj
            self.world.set_state(e, S[j, 1:1 + 13], S[j, 1 + 13:])
        self.ring[idx] = self.wait
        self.sp[idx], self.u[idx] = self.wait, self.wait
        self.fn[idx], self.hist[idx], self.tick0[idx], self.steps[idx] = 0, 0.0, 0, 0
        self.acts[idx], self.ret[idx], self.lim[idx], self.rlast[idx], self.ilast[idx], self.jd[idx], self.rest[idx] = 0.0, 0.0, 0.0, 0.0, 0, 0.0, 0.0
        self.vring[idx] = np.inf
        self.nexp[idx] = self.rng.uniform(0, 1 / self.fps, k)
        off = (pose - self.base) * np.array([1e-3, 1e-3, 1e-3, *np.radians([1.0, 1.0, 1.0])])
        self.q[idx], self.qd[idx] = off @ self.jq.T, 0.0
        self.enc.reset(idx, self.q[idx], self.rng)
        self.prev_pos[idx] = self._truth(idx)[0]

    def reset(self, *, seed: int | None = None, options=None):
        del options
        if seed is not None:
            self.rng = np.random.default_rng(seed)
        self._reset_envs(np.arange(self.num_envs))
        return self._obs(np.arange(self.num_envs)), {}

    def reset_cases(self, cases: list[dict], truths: list, draws: dict) -> np.ndarray:
        """The first len(cases) envs replay `cases` (rl/catchthrow.py Cases: {ball, xy, h, v}) against the given balls and
        draws; the rest are untouched. -> their observations."""
        from .catchthrow import Cases

        self.cases = Cases(cases)
        n = len(cases)
        if n > self.num_envs:
            raise ValueError(f"{n} cases for {self.num_envs} envs")
        self._reset_envs(np.arange(n), truths, draws)
        self.cases = None
        return self._obs(np.arange(n))

    # -- the step --------------------------------------------------------------------------------
    def _truth(self, idx) -> tuple[np.ndarray, np.ndarray]:
        S = self.st[idx, -1] if self.steps[idx].any() else self._state(idx)
        out = truth(S, 1, self.center, self.top, 0.0, np.empty((len(idx), 3)))
        out[:, 2] -= self.rb[idx]
        return out[:, :3], out[:, 2]

    def _state(self, idx) -> np.ndarray:
        S = np.zeros((len(idx), NS))
        for j, e in enumerate(np.asarray(idx).tolist()):
            qp, qv = self.world.state(e)
            S[j, 1:14], S[j, 14:] = qp, qv
        return S

    def step(self, actions):
        raw = np.asarray(actions, float)
        if not np.isfinite(raw).all():
            raise ValueError(f"non-finite actions in envs {np.flatnonzero(~np.isfinite(raw).all(1)).tolist()}")
        a = np.clip(raw, -1.0, 1.0)
        if self.action == "rate":  # the held setpoint moves at a·RATE spans a second, inside the stroke and the shield (anti-windup:
            # the integral never runs on past what the shield lets through)
            u = np.clip(self.wait + (self.u - self.wait) * (1.0 - self.leak / self.hz) + a * (RATE / self.hz) * SPAN, self.wait - SPAN, self.wait + SPAN)
            return self.step_pose(self.shield.project(u)[0], a)
        return self.step_pose(self.wait + a * SPAN, a)

    def step_pose(self, poses: np.ndarray, a: np.ndarray | None = None, seq: np.ndarray | None = None):
        """One step on raw pose setpoints (n, 6) mm, deg (the planner's: policy_hz 800), held over the step (`hold`), or `seq` (n, per, 6)
        given tick by tick (poses its last: rl/catchres.py); `a` the action the actor sees."""
        clock = self._clock
        clock(None)
        B = self.num_envs
        c = self.c
        if a is None:
            a = (poses - self.wait) / SPAN
        self.u = np.array(poses)
        clip = np.zeros(B)
        if seq is None:
            w = (np.arange(self.per) + 1.0) / self.per
            s0 = self.sp if self.foh else poses
            seq = s0[:, None] + (poses - s0)[:, None] * w[None, :, None]
        catch_ticks(np.ascontiguousarray(seq), self.tick0, self.per, self.tick, self.ring, self.hist, self.fq, self.fn, clip, self.jd, *self.sargs)  # pyright: ignore[reportCallIssue]  # numba dispatcher: arity unknown to the checker
        self.sp = np.array(poses)
        self.enc.schedule(self.tick0 * self.tick, self.per * self.tick, self.tick / self.sub, self.rng)
        clock("host")
        ds = self.ep.drive
        drive(self.ring, self.tick0, self.per, self.sub, self.tick, self.base, self.ep.level, self.jq, self.jx, self.q, self.qd,
              self.delays, c["kp"] * ds[:, 0], c["kv"] * ds[:, 1], c["vcap"], c["amax"], c["dw"], c["acc_t"], c["brk_t"], c["minv"],
              ds[:, 2].copy(), ds[:, 3].copy(), c["g"], c["n_gear"], c["j0"], POSE_OF_JOINT, SI, self.m_pose, float(RPM_MAX), self.U,
              self.enc.rs, self.enc.qs, self.lim, self.rlast, self.ilast)
        self.enc.arrive((self.tick0 + self.per) * self.tick)
        clock("drive")
        self.world.step(self.per * self.sub, self.U, self.st)
        clock("physics")
        expose3(self.st, self.tick0, self.tick / self.sub, self.nexp, self.fps, self.ep.latency, self.ep.stamp, self.ep.noise_px,
                self.ep.cam_bias, self.ep.drop, self.rng.uniform(size=(B, 8)), self.rng.standard_normal((B, 8, 3)),
                self.law["belief_lag"], self.tick, self.ring, self.rb, self.cam, self.fq, self.fn)
        clock("camera")
        self.tick0 += self.per
        self.steps += 1
        da = a - self.acts[:, -1]
        self.acts[:, :-1], self.acts[:, -1] = self.acts[:, 1:], a
        pos, gap = self._truth(np.arange(B))
        r = np.hypot(pos[:, 0], pos[:, 1])
        broke = ((self.lim[:, FL_VSAT] + self.lim[:, FL_VOVER] + self.lim[:, FL_VRPM] + self.jd[:, 1]) > 0) & (self.limits == "terminate")
        gone = gap < LOST_GAP
        end = self.steps >= self.steps_max
        v = np.linalg.norm(pos - self.prev_pos, axis=1) * self.hz  # mm/s on the plate over the step
        self.vring[:, :-1], self.vring[:, -1] = self.vring[:, 1:], v
        near = np.hypot(pos[:, 0] - self.target[0], pos[:, 1] - self.target[1]) < self.capture_r
        still = (gap < REST_GAP) & (gap > -5.0) & near & (self.vring.mean(1) < REST_V)  # catching/trial.py quality's `still`
        self.rest = np.where(still, self.rest + 1.0 / self.hz, 0.0)
        caught = (self.rest >= CAPTURE_S) & ~broke & self.capture  # at rest on the plate: the episode ends here, the LQR's from now on
        held = still if self.capture else np.ones(B, bool)  # at the time limit: at rest (capture), else on the plate (the plant's `lost`)
        won = (caught | (end & held)) & ~gone & ~broke & (r <= self.R) & (gap >= -5.0)
        done = gone | broke | end | caught
        rew = won.astype(float) + self.alive * ~(gone | broke) - self.pen * (SMOOTH * (da ** 2).mean(1) + CLIP * clip / self.per)
        self.ret += rew
        obs = self._obs(np.arange(B), pos)
        self.prev_pos = pos
        info: dict = {}
        clock("reward_obs")
        idx = np.flatnonzero(done)
        if len(idx):
            info["final_obs"], info["final_idx"] = obs[idx].copy(), idx
            why = np.where(broke, 3, np.where(gone, 1, np.where(won, 0, 2)))  # 0 caught, 1 lost, 2 ended off the plate, 3 limit
            info["episode"] = {"id": self.th_stage[idx].copy(), "success": won[idx].copy(), "why": why[idx], "ret": self.ret[idx].copy(),
                               "len": self.steps[idx].copy(), "vh": self.th_vh[idx].copy(), "ball": self.ball[idx].copy(),
                               "rpm_max": self.lim[idx, FL_RPM].copy(), "load_max": self.lim[idx, FL_LOAD].copy()}
            self.throws.report(self.th_stage[idx], won[idx])
            self._reset_envs(idx)
            obs[idx] = self._obs(idx)
        clock("reset")
        return obs, rew.astype(np.float32), done, np.zeros(B, bool), info

    def _clock(self, stage: str | None) -> None:
        if self.prof is None:
            return
        now = time.perf_counter()
        if stage is not None:
            self.prof[stage] = self.prof.get(stage, 0.0) + now - self._t
        self._t = now

    def _obs(self, idx, pos=None) -> np.ndarray:
        idx = np.asarray(idx)
        return O.observe(self, idx, self._truth(idx)[0] if pos is None else pos)
