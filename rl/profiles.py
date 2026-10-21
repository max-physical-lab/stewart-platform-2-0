"""Where a run executes: everything machine-specific lives here (and in a run's config file), none in the code.

- oscar: the M4 Air (4 P + 6 E cores, 16 GB, fanless, the user's live twin on it): utility QoS + nice 10 (≈5 %
  slower than default, measured; `taskpolicy -b` pins it to the E-cores at 1/5 the speed), 6 env threads and 2 for
  torch (the rest left to the twin and the user), the learner on MPS (1.8× the CPU's samples/s at these nets: rl/bench.py), under ~8 GB, `caffeinate -i` while the run lives, a checkpoint
  every 5 min (sleep, battery or a reboot loses at most that);
- cloud: a c8g box through tools/lane.sh, the run dir synced to S3 after every checkpoint;
- gpu: the JAX/MJX or MuJoCo Warp backend (rl/backend.py: not built yet; the profile names what it will need).
Exploration: gSDE (Raffin et al. 2022; SB3's use_sde), the noise a function of the state redrawn every sde_freq steps:
i.i.d. Gaussian actions at 100 Hz (log σ −1: ±0.37 of the box every 10 ms) shook the ball off by themselves (run o1:
4 % survival at 6.5 M steps, the drives at 65 % torque use).
A run's config file overrides any of these, and the command line overrides the config.
"""

from __future__ import annotations

PPO = {"n_steps": 64, "batch": 8192, "epochs": 5, "lr": 3e-4, "gamma": 0.99, "gae_lambda": 0.95, "ent_coef": 0.0,
       "clip": 0.2, "log_std_init": -2.0, "use_sde": True, "sde_freq": 8, "pi": [256, 256], "vf": [512, 512], "act": "relu"}

PROFILES = {
    "oscar": {"backend": "cpu", "envs": 512, "threads": 6, "torch_threads": 2, "device": "mps", "qos": True, "caffeinate": True,
              "mem_gb": 8.0, "ckpt_s": 300, "eval_every": 5e6, "eval_per_cell": 1, "eval_envs": 128, "sync_s3": False},
    "cloud": {"backend": "cpu", "envs": 2048, "threads": 24, "torch_threads": 6, "device": "cpu", "qos": False, "caffeinate": False,
              "mem_gb": 48.0, "ckpt_s": 300, "eval_every": 1e7, "eval_per_cell": 2, "eval_envs": 256, "sync_s3": True},
    "gpu": {"backend": "mjx", "envs": 16384, "threads": 1, "torch_threads": 8, "device": "cuda", "qos": False, "caffeinate": False,
            "mem_gb": 64.0, "ckpt_s": 300, "eval_every": 5e7, "eval_per_cell": 4, "eval_envs": 1024, "sync_s3": True},
}
S3 = "s3://sp2-artifacts-967512079054/rl/runs"


def resolve(profile: str, config: dict | None = None, overrides: dict | None = None) -> dict:
    """The profile, then the PPO defaults, the run's config file and the command line on top."""
    if profile not in PROFILES:
        raise ValueError(f"profile {profile!r}: one of {sorted(PROFILES)}")
    out = {"profile": profile, **PROFILES[profile], **PPO, "steps": 1e8, "seed": 0, "episode_s": 10.0, "action": "pose", "tilt": None, "algo": "ppo"}
    out.update(config or {})
    out.update({k: v for k, v in (overrides or {}).items() if v is not None})
    return out
