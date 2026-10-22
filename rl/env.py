"""Balance as a Gymnasium vector env: the host's view in, a 6-D pose setpoint out, the RL model in between.

Per step (POLICY_HZ) for the whole batch, no per-env Python: the host's ticks (rl/kernels.py pose_ticks: frames → the
host's filter and the raw camera history; the setpoint into the ring), the drive (rl/drivekern.py: the SERVO42D cascade
on each crank → the plate's trajectory), the level's F(t) on the ball (rl/forcing.py), one `mujoco.rollout` over every
env (its thread pool; each env its ball variant, rl/dr.py), the camera's frames (`expose`). Resets are vectorized.

Action: a ∈ [−1, 1]⁶ → the setpoint base + a·BOX (rl/region.py; pose order x y z roll pitch yaw; `pivot_frame`: the
translation counted at the ball's pivot, rl/pivot.py; "res": the LQR's command every tick + a, rl/residual.py), held for
the step (`hold` "foh": ramped over the step's ticks; `policy_hz` the decision rate: ablations). The shield: a is
clipped to the box (the executed action, which the actor observes); the reward pays SHIELD per unit of clip (every
family: "rate" also for its held setpoint's clip; "tilt"'s cap is its named wrapper's). Non-finite actions raise. No
rate limit, no slew, no braking rule: the drive model is the limit.
Reward: rl/reward.py (task, wear and safety terms, weighted by `reward`); the ball off the plate ends the episode
(terminated; the lost future is the penalty). Episodes EPISODE s (truncated: bootstrapped). Levels (rl/disturb.py) come
from `teacher` (rl/teacher.py), which also hears how each ended (`report`). Observation: rl/obs.py (actor, then critic).
"""

from __future__ import annotations

import json
import time

import gymnasium as gym
import mujoco
import numba
import numpy as np
from gymnasium.vector import AutoresetMode
from mujoco import rollout  # pyright: ignore[reportAttributeAccessIssue]  # the typings/ stubs lack mujoco.rollout

from balance.camera import Camera

from . import law as L, obs as O, pivot
from .policy import expo
from .cascade import constants
from .disturb import Levels
from .dr import DRSpec, adr, episode, episode_each, physics
from .drivekern import RING, drive, frame
from .encoder import Encoders
from .forcing import apply
from .kernels import FRAMES, expose, pose_ticks, truth
from .kf import Batch
from .model import POSE_OF_JOINT, SI, SUBSTEPS, ball_of, build, home_qpos, start_state
from .region import DELTA_BOX, box_of, over, setpoint, unit
from .belief import Belief
from .residual import RES_FAMILIES, Residual
from .reward import TERMS, Reward
from .teacher import Fixed

POLICY_HZ = 100
EPISODE = 10.0  # s
RATE_BOX = 4.0  # boxes per second at full rate action (the "rate" family)


class PoseEnv(gym.vector.VectorEnv):
    metadata = {"autoreset_mode": AutoresetMode.SAME_STEP}

    def __init__(self, num_envs: int = 64, law: dict | None = None, dr: DRSpec = DRSpec(), seed: int = 0, nthread: int = 1,
                 episode_s: float = EPISODE, teacher=None, action: str = "pose", tilt: dict | None = None,
                 hold: str = "zoh", policy_hz: int = POLICY_HZ, reward: dict | None = None, enc: bool = True,
                 expo: float = 1.0, obs_bias: bool = True, pivot_frame: bool = False, belief: str = "lagged"):
        """action "rate": a moves the held setpoint by a·RATE_BOX/POLICY_HZ boxes a step (clipped to the box; the executed action = the
        setpoint / BOX); "delta": the setpoint is the encoders' pose (rl/encoder.py, as the host has it) + a·DELTA_BOX boxes (clipped
        likewise); "tilt": the named ablation (rl/tilt.py: a 2-D tilt rate about the ball's pivot, integrated every tick with its
        wrappers; `tilt` overrides its slew (deg/s), lift (× g), s_min (mm), cap (deg)); its executed action in the observation is the
        tick's pose off the base / BOX; "res", "res_aw", "cone": rl/residual.py."""
        self.law = lw = L.load() if law is None else law
        self.num_envs, self.nthread, B = num_envs, nthread, num_envs
        self.rng = np.random.default_rng(seed)
        self.dr, self.teacher = dr, teacher or Fixed(duration=episode_s)
        self.hz, self.foh = policy_hz, {"zoh": False, "foh": True}[hold]  # ablations: decision rate, first-order hold
        self.per, self.sub, self.tick = int(lw["rate"] // policy_hz), SUBSTEPS, 1.0 / lw["rate"]
        if self.per * policy_hz != lw["rate"]:
            raise ValueError(f"policy_hz {policy_hz} does not divide the host rate {lw['rate']}")
        self.steps_max = int(round(episode_s * policy_hz))
        self.models = [build(lw, d) for d in physics(dr, self.rng)]
        balls = [ball_of(lw, d) for d in physics(dr, np.random.default_rng(seed))]  # the same draws (same seed)
        self.ball_mass, self.ball_k = np.array([b.mass for b in balls]), np.array([b.k for b in balls])
        m = self.models[0]
        self.datas = [mujoco.MjData(m) for _ in range(nthread)]
        self.runner = rollout.Rollout(nthread=nthread) if nthread > 1 else None
        numba.set_num_threads(max(1, min(nthread, numba.config.NUMBA_NUM_THREADS)))  # pyright: ignore[reportPrivateImportUsage, reportAttributeAccessIssue]  -- numba fills config at import (no stub)
        self.sspec = mujoco.mjtState.mjSTATE_FULLPHYSICS
        self.cspec = int(mujoco.mjtState.mjSTATE_CTRL | mujoco.mjtState.mjSTATE_XFRC_APPLIED)
        self.xcol = m.nu + 6 * m.body("ball").id
        self.base, self.box = np.asarray(lw["base"], float), box_of(lw)
        pl, self.ball = lw["plate"], ball_of(lw)
        self.center, self.top, self.R, self.rb = np.asarray(pl["center"], float), float(pl["top"]), float(pl["radius"]), self.ball.radius * 1e3
        rig = json.loads((L.ASSETS / "rig.json").read_text())
        cam = Camera(rig)
        self.fps = float(rig["camera"]["fps"])
        self.cam_dist = float(abs((self.center[2] + self.base[2] + self.top + self.rb - cam.eye[2]) / cam.dir[2]))  # to the ball
        self.mm_per_px = self.cam_dist / cam.f
        self.c = constants(lw)
        self.jq, self.jx = frame(lw)
        self.enc, self.enc_obs = Encoders(B, 1.0 / policy_hz, self.c["n_gear"], self.jx, SI), enc  # obs: the ablation
        self.m_pose = np.asarray(lw["inertia"], float)
        d = mujoco.MjData(m)
        d.qpos[:] = home_qpos(m, self.base)
        mujoco.mj_forward(m, d)
        self.template = np.empty(mujoco.mj_stateSize(m, self.sspec))
        mujoco.mj_getState(m, d, self.template, self.sspec)
        self.S = np.tile(self.template, (B, 1))
        self.U = np.zeros((B, self.per * self.sub, m.nu + 6 * m.nbody))
        self.st = np.empty((B, self.per * self.sub, len(self.template)))
        self.kf = Batch.new(B)
        self.expd, self.ring = np.zeros((B, 2)), np.tile(self.base, (B, RING, 1))
        self.fq, self.fn, self.hist = np.zeros((B, FRAMES, 4)), np.zeros(B, np.int64), np.zeros((B, O.H, 4))
        self.nexp, self.tick0, self.steps = np.zeros(B), np.zeros(B, np.int64), np.zeros(B, np.int64)
        self.q, self.qd, self.load = np.zeros((B, 6)), np.zeros((B, 6)), np.zeros(B)
        self.ep = episode(dr, self.rng, B, len(self.models), self.cam_dist)
        self.delays, self.noise_mm, self.lv, self.ids, self.ou = np.zeros((B, 6)), np.zeros(B), Levels.empty(B), np.full(B, -1), np.zeros((B, 2))
        self.mass, self.kball = np.full(B, self.ball.mass), np.full(B, self.ball.k)
        self.emax, self.ret, self.prev, self.e2 = np.zeros(B), np.zeros(B), np.zeros((B, 2)), np.zeros(B)
        self.models_env: list = [m] * B
        self.acts, self.adr_axis, self.tn, self.tw = np.zeros((B, O.A, 6)), np.full(B, -1), np.zeros((B, 2)), np.zeros((B, 2))  # tn, tw: tilt's
        self.prof: dict | None = None
        self._t = 0.0
        self.single_observation_space = gym.spaces.Box(-np.inf, np.inf, (O.ACTOR + O.CRITIC,), np.float32)
        self.action = action
        self.held, self.sp = np.zeros((B, 6)), np.tile(self.base, (B, 1))  # sp: the last setpoint (the hold's start)
        self.expo, self.obs_bias = float(expo), obs_bias  # obs_bias False: the filter's bias channel zeroed (an ablation)
        self.pivot_frame, self.pivot = pivot_frame, pivot.of_law(lw)  # rl/pivot.py
        if (pivot_frame and action != "delta") or (action in RES_FAMILIES and enc):  # rl/pivot.py; rl/obs.py aux: the enc slot
            raise ValueError(f"the pivot frame is the delta family's, not {action!r}; the residual sees no encoders")
        self.res = Residual(self) if action in RES_FAMILIES else None  # rl/residual.py: the LQR every tick + the residual
        self.reward = Reward(**(reward or {}))  # rl/reward.py: its terms summed over live env-steps (rl/diag.py drains them)
        self.terms, self.nterm, self.bel = np.zeros(len(TERMS)), 0, Belief(self, belief)  # rl/belief.py: the camera's plate
        if action == "tilt":  # the ablation's state (its module is imported only then)
            from .tilt import setup
            self.tilt_args = setup(self.box, tilt)
        self.single_action_space = gym.spaces.Box(-1.0, 1.0, (2 if action == "tilt" else 6,), np.float32)
        self.observation_space = gym.vector.utils.batch_space(self.single_observation_space, B)
        self.action_space = gym.vector.utils.batch_space(self.single_action_space, B)

    # -- episodes --------------------------------------------------------------------------------
    def _reset_envs(self, idx: np.ndarray) -> None:
        if not len(idx):
            return
        k = len(idx)
        lv, ids = self.teacher.sample(k, self.rng)
        per_level = getattr(self.teacher, "dr_rng", None)  # a benchmark's: each level's own draws, whatever came before
        ep = (episode(self.dr, self.rng, k, len(self.models), self.cam_dist) if per_level is None else
              episode_each(self.dr, [per_level(i) for i in ids.tolist()], len(self.models), self.cam_dist))
        lam = getattr(self.teacher, "lam", None)
        if lam is not None and self.dr.on:
            from .teacher import P_BOUNDARY
            self.adr_axis[idx] = adr(ep, self.dr, lam, self.rng, P_BOUNDARY)
        for f in ("latency", "noise_px", "level", "stamp", "ddelay", "variant", "cam_bias", "drop", "drive"):
            getattr(self.ep, f)[idx] = getattr(ep, f)
        self.delays[idx] = np.maximum(0.0, self.c["td"] + ep.ddelay)
        self.noise_mm[idx] = ep.noise_px * self.mm_per_px
        self.mass[idx], self.kball[idx] = self.ball_mass[ep.variant], self.ball_k[ep.variant]
        for i, v in zip(idx.tolist(), ep.variant.tolist()):  # mujoco.rollout takes a list of models
            self.models_env[i] = self.models[v]
        self.lv.put(idx, lv)
        self.ids[idx], self.ou[idx] = ids, 0.0
        self.kf.reset(idx, 0.0)
        self.expd[idx], self.ring[idx] = self.base[3:5], self.base
        self.fn[idx], self.hist[idx], self.tick0[idx], self.steps[idx] = 0, 0.0, 0, 0
        self.acts[idx], self.emax[idx], self.ret[idx], self.e2[idx] = 0.0, 0.0, 0.0, 0.0
        self.held[idx], self.sp[idx], self.tn[idx], self.tw[idx] = 0.0, self.base, 0.0, 0.0
        if self.res is not None:
            self.res.reset(idx)
        self.nexp[idx] = self.rng.uniform(0, 1 / self.fps, k)
        pose = np.tile(self.base, (k, 1))
        pose[:, 3:5] += ep.level
        off = (pose - self.base) * np.array([1e-3, 1e-3, 1e-3, *np.radians([1.0, 1.0, 1.0])])
        self.q[idx], self.qd[idx] = off @ self.jq.T, 0.0
        self.bel.reset(self, idx)  # the encoders' (rl/encoder.py) and the camera's belief of the plate (rl/belief.py)
        self.S[idx] = start_state(self.template, self.models[0].nq, pose, lv.x0, lv.v0, self.center, self.top + self.rb)
        self.prev[idx] = self._truth(idx)[0]

    def reset(self, *, seed: int | None = None, options=None):
        del options  # the gymnasium signature; this env takes none
        if seed is not None:
            self.rng = np.random.default_rng(seed)
        self._reset_envs(np.arange(self.num_envs))
        return self._obs(np.arange(self.num_envs)), {}

    # -- the step --------------------------------------------------------------------------------
    def _truth(self, idx) -> tuple[np.ndarray, np.ndarray]:
        out = truth(self.S[idx], 1, self.center, self.top, self.rb, np.empty((len(idx), 3)))
        return out[:, :2], out[:, 2]

    def step(self, actions):
        clock = self._clock
        clock(None)
        raw = np.asarray(actions, float)
        if not np.isfinite(raw).all():
            raise ValueError(f"non-finite actions in envs {np.flatnonzero(~np.isfinite(raw).all(1)).tolist()}")
        inside = np.clip(raw, -1.0, 1.0)
        clip = np.abs(raw - inside).sum(1)  # what the shield cut (every family pays it; not the expo curve's reshaping)
        a = expo(inside, self.expo)  # the action's expo curve (rl/policy.py; 1: none)
        B, c = self.num_envs, self.c
        if self.action == "tilt":
            from .tilt import host_ticks
            host_ticks(a, self.tick0, self.per, self.tick, self.ball.k, self.law["kf_lag"], *self.tilt_args, self.pivot,
                       self.base, self.tn, self.tw, self.expd, self.ring, self.fq, self.fn, self.hist, self.kf.args())
            a = unit(self.ring[np.arange(B), (self.tick0 + self.per - 1) % RING] - self.base)  # its cap is its own wrapper's
        elif self.res is not None:
            clip += self.res.ticks(a)  # the executed action: the residual (the setpoint is u + it, rl/residual.py)
        else:
            if self.action in ("rate", "delta"):
                want = (self.held + a * RATE_BOX / self.hz if self.action == "rate" else
                        unit(self.enc.pose(np.arange(B), self.ep.level)) + a * DELTA_BOX if not self.pivot_frame else
                        unit(pivot.delta(self.enc.pose(np.arange(B), self.ep.level), a, DELTA_BOX * self.box, self.pivot, self.box)))
                self.held = np.clip(want, -1.0, 1.0)
                clip += np.abs(want - self.held).sum(1)
                a = self.held.copy()
            sp = self.base + setpoint(a)
            pose_ticks(self.sp if self.foh else sp, sp, self.tick0, self.per, self.tick, self.ball.k, self.law["kf_lag"], self.expd,
                       self.ring, self.fq, self.fn, self.hist, self.kf.args())
            self.sp = sp
        self.enc.schedule(self.tick0 * self.tick, self.per * self.tick, self.tick / self.sub, self.rng)
        clock("host")
        ds = self.ep.drive
        drive(self.ring, self.tick0, self.per, self.sub, self.tick, self.base, self.ep.level, self.jq, self.jx, self.q, self.qd,
              self.delays, c["kp"] * ds[:, 0], c["kv"] * ds[:, 1], c["vcap"], c["amax"], c["dw"], c["acc_t"], c["brk_t"],
              c["minv"], ds[:, 2].copy(), ds[:, 3].copy(), c["g"], c["n_gear"], c["j0"], POSE_OF_JOINT, SI, self.m_pose,
              self.U, self.load, self.enc.rs, self.enc.qs)
        self.enc.arrive((self.tick0 + self.per) * self.tick)
        F = apply(self.lv, self.tick0, self.per, self.sub, self.tick, self.ou, self.mass, self.kball,
                  np.empty((B, self.per * self.sub, 3)))
        self.U[:, :, self.xcol:self.xcol + 3] = F
        clock("drive")
        kw = {"control_spec": self.cspec, "skip_checks": True, "nstep": self.U.shape[1], "state": self.st}
        if self.runner is not None:
            self.runner.rollout(self.models_env, self.datas, self.S, self.U, **kw)
        else:
            rollout.rollout(self.models_env, self.datas[0], self.S, self.U, **kw)
        clock("physics")
        self.S = self.st[:, -1].copy()
        expose(self.st, 1, self.tick0, self.tick / self.sub, self.nexp, self.fps, self.ep.latency, self.ep.stamp,
               self.noise_mm, self.ep.cam_bias, self.ep.drop, self.rng.uniform(size=(B, 8)), self.bel.view(self),
               self.tick, self.bel.cur, self.center, self.top, self.rb, self.rng.standard_normal((B, 8, 2)), self.fq, self.fn)
        clock("camera")
        self.tick0 += self.per
        self.steps += 1
        da = a - self.acts[:, -1]
        self.acts[:, :-1], self.acts[:, -1] = self.acts[:, 1:], a
        plate = np.empty((B, 6))
        plate[:, POSE_OF_JOINT] = self.S[:, 1:7] / SI[POSE_OF_JOINT]
        clip += over(plate - self.base).sum(1)  # the plate outside the region (overshoot; rl/region.py over)
        pos, gap = self._truth(np.arange(B))
        e = np.hypot(pos[:, 0], pos[:, 1])
        self.emax, self.e2 = np.maximum(self.emax, e), self.e2 + e * e
        off = (e > self.R) | (gap < -self.rb)
        terms = self.reward(e, (pos - self.prev) * self.hz, self.load, clip, da, self.R, 1.0 / self.hz)
        rew = np.where(off, 0.0, terms.sum(0))
        on = ~off
        self.terms += terms[:, on].sum(1)
        self.nterm += int(on.sum())
        self.ret += rew
        trunc = (self.steps >= self.steps_max) & ~off
        obs = self._obs(np.arange(B), pos)
        self.prev = pos
        info: dict = {}
        clock("reward_obs")
        done = np.flatnonzero(off | trunc)
        if len(done):
            info["final_obs"], info["final_idx"] = obs[done].copy(), done
            info["episode"] = {"id": self.ids[done].copy(), "survived": trunc[done].copy(), "margin": self.R - self.emax[done],
                               "ret": self.ret[done].copy(), "len": self.steps[done].copy(), "load": self.load[done].copy(),
                               "rms": np.sqrt(self.e2[done] / np.maximum(self.steps[done], 1))}
            ep = info["episode"]
            self.teacher.report(ep["id"], ep["survived"], ep["margin"], ep["ret"])
            adr_report = getattr(self.teacher, "adr_report", None)
            if adr_report is not None:
                for i, ok in zip(done.tolist(), ep["survived"].tolist()):
                    if self.adr_axis[i] >= 0:
                        adr_report(int(self.adr_axis[i]), bool(ok))
            self._reset_envs(done)
            obs[done] = self._obs(done)
        clock("reset")
        return obs, rew.astype(np.float32), off, trunc, info

    def _clock(self, stage: str | None) -> None:
        """Stage timer (rl/bench.py sets `prof` to a dict): seconds per stage since the previous call."""
        if self.prof is None:
            return
        now = time.perf_counter()
        if stage is not None:
            self.prof[stage] = self.prof.get(stage, 0.0) + now - self._t
        self._t = now

    def _obs(self, idx, pos=None) -> np.ndarray:
        idx = np.asarray(idx)
        if pos is None:
            pos = self._truth(idx)[0]
        o = np.zeros((len(idx), O.ACTOR + O.CRITIC), np.float32)
        t_now = self.tick0[idx] * self.tick
        enc = (unit(self.enc.pose(idx, self.ep.level[idx])), self.enc.age(idx, t_now)) if self.enc_obs else None
        O.actor(o, self.kf, idx, self.hist[idx], t_now, self.acts[idx], enc, self.obs_bias, None if self.res is None else self.res.aux(idx))
        pose = self.S[idx][:, 1:7]  # joint order, SI
        pose_off = np.empty((len(idx), 6))
        pose_off[:, POSE_OF_JOINT] = pose / SI[POSE_OF_JOINT]
        O.critic(o, pos, (pos - self.prev[idx]) * self.hz, unit(pose_off - self.base), self.ep, idx, self.ep.drive[idx],
                 self.lv.take(idx), t_now, self.ou[idx])
        return o
