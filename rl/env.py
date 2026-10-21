"""Balance as a Gymnasium vector env: the host's view in, a tilt rate out, the RL model in between.

Per step (100 Hz) for the whole batch: the host's 8 ticks (rl/kernels.py
host_ticks: frames → the host's own filter → the Balancer's tilt limits →
setpoints), the actuator inputs (`controls`), one `mujoco.rollout` call over
every env (per·SUBSTEPS = 16 substeps each, its thread pool; each env its physics variant,
rl/dr.py), the camera's frames (`expose`). No per-env Python in a step;
resets are vectorized over the envs that end.

Observation (float32, OBS_ACTOR first: what the real host has; then the
critic's privileged rest, asymmetric actor-critic):
  actor  [est pos/100 mm, est vel/500 mm/s, est bias/500 mm/s², σ/10 mm, ok, n/sin cap, w/slew, last action] (14)
  critic [true pos/100, true vel/500, plate tilt error vs setpoint (roll, pitch)/1°, level/1.5°, latency/40 ms,
          noise/1 px, ω scale, inertia scale] (12)
Action: tilt rate, a ∈ [−1, 1]² (rl/tilt.py). Reward: exp(−|e|²/2·10²) − 0.05|Δa|² − 0.02(|n|/sin cap)²,
−20 when the ball leaves the plate (terminated). Episodes EPISODE s (truncated). Starts as balance/montecarlo.py
draws them (balance/scenarios.py kinds): offset (≤ 90 mm, at rest), flick (200–600 mm/s), push (300–800 mm/s²
for 0.2–0.8 s), drop (≤ 60 mm out, 10–40 mm up, ±141 mm/s).
Autoreset: same step (gymnasium AutoresetMode.SAME_STEP); the ended envs' last observation is info["final_obs"].
"""

from __future__ import annotations

import json
import time

import gymnasium as gym
import numba
import mujoco
import numpy as np
from gymnasium.vector import AutoresetMode
from mujoco import rollout  # pyright: ignore[reportAttributeAccessIssue]  # the typings/ stubs lack mujoco.rollout

from balance.camera import Camera

from . import law as L
from .dr import DRSpec, Episode, episode, physics
from .kernels import FRAMES, RING, controls, expose, host_ticks, truth
from .kf import Batch
from .model import POSE_OF_JOINT, SI, SUBSTEPS, ball_of, build, home_qpos
from .starts import Starts
from .tilt import LIFT, POLICY_HZ, SLEW, S_MIN, TILT_MAX

OBS_ACTOR, OBS_CRITIC = 14, 12
EPISODE = 5.0  # s
SCALE_E = 10.0  # mm: the reward's position scale
OFF = 20.0  # penalty when the ball leaves


class BalanceEnv(gym.vector.VectorEnv):
    metadata = {"autoreset_mode": AutoresetMode.SAME_STEP}

    def __init__(self, num_envs: int = 64, law: dict | None = None, dr: DRSpec = DRSpec(), seed: int = 0, nthread: int = 1,
                 episode_s: float = EPISODE):
        self.law = L.load() if law is None else law
        lw = self.law
        self.num_envs, self.nthread = num_envs, nthread
        self.rng = np.random.default_rng(seed)
        self.dr = dr
        self.per, self.sub = int(lw["rate"] // POLICY_HZ), SUBSTEPS
        self.tick = 1.0 / lw["rate"]
        self.steps_max = int(round(episode_s * POLICY_HZ))
        self.draws = physics(dr, self.rng)
        self.models = [build(lw, d) for d in self.draws]
        self.omega_of = np.array([d.omega for d in self.draws])
        self.inertia_of = np.array([d.inertia for d in self.draws])
        m = self.models[0]
        self.datas = [mujoco.MjData(m) for _ in range(nthread)]
        self.runner = rollout.Rollout(nthread=nthread) if nthread > 1 else None
        numba.set_num_threads(max(1, min(nthread, numba.config.NUMBA_NUM_THREADS)))  # the kernels' prange over envs  # pyright: ignore[reportPrivateImportUsage, reportAttributeAccessIssue]  -- numba fills config at import (no stub)
        self.spec_state = mujoco.mjtState.mjSTATE_FULLPHYSICS
        self.nstate = mujoco.mj_stateSize(m, self.spec_state)
        self.cspec = int(mujoco.mjtState.mjSTATE_CTRL | mujoco.mjtState.mjSTATE_XFRC_APPLIED)
        self.ball_body = m.body("ball").id
        self.ball_qadr, self.ball_dadr = m.joint("ball").qposadr[0], m.joint("ball").dofadr[0]
        self.base = np.asarray(lw["base"], float)
        self.c = np.asarray(lw["pivot"], float)
        self.cap_deg = min(TILT_MAX, lw["cap"])  # the Balancer's: min(spec, the ball's certified cap) (balance/scenarios.py)
        self.cap_sin = float(np.sin(np.radians(self.cap_deg)))
        pl = lw["plate"]
        self.center, self.top = np.asarray(pl["center"], float), float(pl["top"])
        self.ball = ball_of(lw)
        self.rb = self.ball.radius * 1e3
        cam = Camera(json.loads((L.ASSETS / "rig.json").read_text()))
        self.fps = float(json.loads((L.ASSETS / "rig.json").read_text())["camera"]["fps"])
        z_ball = self.center[2] + self.base[2] + self.top + self.rb
        self.cam_dist = float(abs((z_ball - cam.eye[2]) / cam.dir[2]))  # mm, camera to a ball on the plate's center
        self.mm_per_px = self.cam_dist / cam.f
        self.delay0 = np.array([lw["dofs"][n]["delay"] for n in ("x", "y", "z", "yaw", "pitch", "roll")])
        B = num_envs
        self.template = np.empty(self.nstate)
        d = mujoco.MjData(m)
        d.qpos[:] = home_qpos(m, self.base)
        mujoco.mj_forward(m, d)
        mujoco.mj_getState(m, d, self.template, self.spec_state)
        self.S = np.tile(self.template, (B, 1))
        self.U = np.zeros((B, self.per * self.sub, m.nu + 6 * m.nbody))
        self.st = np.empty((B, self.per * self.sub, self.nstate))
        self.kf = Batch.new(B)
        self.n, self.w, self.expd = np.zeros((B, 2)), np.zeros((B, 2)), np.zeros((B, 2))
        self.ring = np.tile(self.base, (B, RING, 1))
        self.fq, self.fn = np.zeros((B, FRAMES, 4)), np.zeros(B, np.int64)
        self.nexp, self.tick0, self.steps = np.zeros(B), np.zeros(B, np.int64), np.zeros(B, np.int64)
        self.last = np.zeros((B, 2))
        self.ep = Episode()
        self.delays, self.noise_mm = np.zeros((B, 6)), np.zeros(B)
        self.starts = Starts(self, self.rng)
        self.models_env: list = [m] * B
        self.prev_pos = np.zeros((B, 2))
        self.prof: dict | None = None
        self._t = 0.0
        self.single_observation_space = gym.spaces.Box(-np.inf, np.inf, (OBS_ACTOR + OBS_CRITIC,), np.float32)
        self.single_action_space = gym.spaces.Box(-1.0, 1.0, (2,), np.float32)
        self.observation_space = gym.vector.utils.batch_space(self.single_observation_space, B)
        self.action_space = gym.vector.utils.batch_space(self.single_action_space, B)

    # -- episodes --------------------------------------------------------------------------------
    def _reset_envs(self, idx: np.ndarray) -> None:
        if not len(idx):
            return
        k = len(idx)
        ep = episode(self.dr, self.rng, k, len(self.models), self.cam_dist)
        if not len(self.ep.latency):
            self.ep = episode(self.dr, self.rng, self.num_envs, len(self.models), self.cam_dist)
        for f in ("latency", "noise_px", "level", "stamp", "ddelay", "variant", "cam_bias", "drop"):
            getattr(self.ep, f)[idx] = getattr(ep, f)
        self.delays[idx] = np.maximum(0.0, self.delay0 + ep.ddelay)
        self.noise_mm[idx] = ep.noise_px * self.mm_per_px
        for i, v in zip(idx.tolist(), ep.variant.tolist()):
            self.models_env[i] = self.models[v]
        self.kf.reset(idx, 0.0)
        self.n[idx], self.w[idx], self.expd[idx] = 0.0, 0.0, self.base[3:5]
        self.ring[idx] = self.base
        self.fn[idx], self.tick0[idx], self.steps[idx], self.last[idx] = 0, 0, 0, 0.0
        self.nexp[idx] = self.rng.uniform(0, 1 / self.fps, k)
        self.S[idx] = self.template
        pose = np.tile(self.base, (k, 1))
        pose[:, 3:5] += ep.level
        self.S[idx, 1:7] = pose[:, POSE_OF_JOINT] * SI[POSE_OF_JOINT]
        self.starts.place(idx, pose)
        self.prev_pos[idx] = self._truth(idx)[0]

    def reset(self, *, seed: int | None = None, options=None):
        del options  # the gymnasium signature; this env takes none
        if seed is not None:
            self.rng = np.random.default_rng(seed)
            self.starts.rng = self.rng
        self.ep = Episode()
        self._reset_envs(np.arange(self.num_envs))
        return self._obs(np.arange(self.num_envs)), {}

    # -- the step --------------------------------------------------------------------------------
    def _truth(self, idx) -> tuple[np.ndarray, np.ndarray]:
        """(plate-frame ball xy mm, gap mm) from S."""
        out = truth(self.S[idx], 1, self.center, self.top, self.rb, np.empty((len(idx), 3)))
        return out[:, :2], out[:, 2]

    def step(self, actions):
        clock = self._clock
        clock(None)
        a = np.clip(np.asarray(actions, float), -1.0, 1.0)
        B, lw = self.num_envs, self.law
        kfa = self.kf.args()
        host_ticks(a, self.tick0, self.per, self.tick, self.ball.k, lw["kf_lag"], self.cap_sin, SLEW, LIFT, S_MIN,
                   self.c, self.base, self.n, self.w, self.expd, self.ring, self.fq, self.fn, kfa)
        clock("host")
        nu = self.models[0].nu
        controls(self.ring, self.tick0, self.per, self.sub, self.tick, self.delays, self.ep.level, POSE_OF_JOINT, SI,
                 self.U[:, :, :nu])
        self.starts.forces(self.U, nu)
        clock("controls")
        if self.runner is not None:
            self.runner.rollout(self.models_env, self.datas, self.S, self.U, control_spec=self.cspec, skip_checks=True, nstep=self.U.shape[1], state=self.st)
        else:
            rollout.rollout(self.models_env, self.datas[0], self.S, self.U, control_spec=self.cspec, skip_checks=True, nstep=self.U.shape[1], state=self.st)
        clock("physics")
        st = self.st
        self.S = st[:, -1].copy()
        rz = self.rng.standard_normal((B, 8, 2))
        ru = self.rng.uniform(size=(B, 8))
        expose(st, 1, self.tick0, self.tick / self.sub, self.nexp, self.fps, self.ep.latency, self.ep.stamp, self.noise_mm, self.ep.cam_bias, self.ep.drop, ru,
               lw["belief_lag"], self.tick, self.ring, self.center, self.top, self.rb, rz, self.fq, self.fn)
        clock("camera")
        self.tick0 += self.per
        self.steps += 1
        self.starts.events()
        pos, gap = self._truth(np.arange(B))
        e = np.hypot(pos[:, 0], pos[:, 1])
        off = (e > self.law["plate"]["radius"]) | (gap < -self.rb)
        rew = np.exp(-(e / SCALE_E) ** 2 / 2) - 0.05 * np.sum((a - self.last) ** 2, 1) - 0.02 * (np.hypot(*self.n.T) / self.cap_sin) ** 2
        rew = np.where(off, -OFF, rew)
        self.last = a
        trunc = (self.steps >= self.steps_max) & ~off
        obs = self._obs(np.arange(B), pos)
        self.prev_pos = pos
        info: dict = {}
        clock("reward_obs")
        done = np.flatnonzero(off | trunc)
        if len(done):
            info["final_obs"] = obs[done].copy()
            info["final_idx"] = done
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
        k = self.kf
        idx = np.asarray(idx)
        if pos is None:
            pos = self._truth(idx)[0]
        ok = k.ok[idx]
        o = np.zeros((len(idx), OBS_ACTOR + OBS_CRITIC), np.float32)
        x = k.x[idx]
        o[:, 0:2] = np.where(ok[:, None], x[:, :, 0] / 100, 0)
        o[:, 2:4] = np.where(ok[:, None], x[:, :, 1] / 500, 0)
        o[:, 4:6] = np.where(ok[:, None], x[:, :, 2] / 500, 0)
        o[:, 6] = np.where(ok, np.sqrt(np.maximum(k.P[idx, 0, 0], 0)) / 10, 0)
        o[:, 7] = ok
        o[:, 8:10] = self.n[idx] / self.cap_sin
        o[:, 10:12] = self.w[idx] / (SLEW * np.pi / 180)
        o[:, 12:14] = self.last[idx]
        c = OBS_ACTOR
        o[:, c:c + 2] = pos / 100
        o[:, c + 2:c + 4] = (pos - self.prev_pos[idx]) * POLICY_HZ / 500
        sp = self.ring[idx, (self.tick0[idx] - 1) % RING]
        tilt = self.S[idx][:, [6, 5]] / SI[3]  # plate joints roll, pitch (deg)
        o[:, c + 4:c + 6] = tilt - sp[:, 3:5] - self.ep.level[idx]
        o[:, c + 6:c + 8] = self.ep.level[idx] / 1.5
        o[:, c + 8] = self.ep.latency[idx] / 0.04
        o[:, c + 9] = self.ep.noise_px[idx]
        v = self.ep.variant[idx]
        o[:, c + 10] = self.omega_of[v]
        o[:, c + 11] = self.inertia_of[v]
        return o
