"""Where a run executes: everything machine-specific lives here (and in a run's config file), none in the code.

- oscar: the M4 Air (4 P + 6 E cores, 16 GB, fanless), the whole machine for RL since 2026-10-21 (the live twin
  paused): default QoS (`qos`: utility + nice 10 when the twin shares it, ≈5 % slower; `taskpolicy -b` pins to the
  E-cores at 1/5 the speed), 8 env threads and 2 for torch, the learner on MPS (1.8× the CPU's samples/s at these
  nets: rl/bench.py), under ~12 GB, `caffeinate -i` while the run lives, a checkpoint every 5 min (sleep, battery or
  a reboot loses at most that), 6 evaluation levels per (margin bin, family) cell (~1100 on the 10k bank: the paired
  RL − LQR regret's per-level sd 16.3 mm wants ~1016 for ±1 mm, rl/regret.py levels_needed);
- cloud: a c8g box through tools/lane.sh, the run dir synced to S3 after every checkpoint;
- gpu: the JAX/MJX or MuJoCo Warp backend (rl/backend.py: not built yet; the profile names what it will need).
Exploration: a state-independent Gaussian (SB3's default head), σ in box units. Not gSDE: SB3's gSDE σ is the
latent's norm times its σ matrix, so log σ −2 on a 256-ReLU latent explored at 0.67 box at init and 1.1 box (9°,
13 mm) by 0.2 M steps, growing with the features; PPO's KL ran 0.1–1.2 and the mean went bang-bang (|Δa| 0.6 box a
step, drive load 0.7): runs o2 and d2 (d2 calibrated to 0.1 box at init and still collapsed after 3 M steps). The
i.i.d. head at 0.135 (d1) stayed stable (KL 0.005–0.02) and moved the curriculum. σ is the first-order knob, 16 M
steps each on the same levels: 0.05 (d3) learned nothing (frontier 0), 0.135 (d1) 0.08, 0.25 (d6) 0.20 (the LQR
0.18 there: matched at ~12 M, passed by 16 M; m* 140 → 120). A KL-steered lr (d5, kl_target 0.01, rsl_rl's rule)
ran the lr to 1e-2 and the σ down to 0.05 and learned nothing: off by default. γ 0.995 (d4) ≈ 0.99.
A run's config file overrides any of these, and the command line overrides the config.
"""

from __future__ import annotations

PPO = {"n_steps": 64, "batch": 8192, "epochs": 5, "lr": 3e-4, "gamma": 0.99, "gae_lambda": 0.95, "ent_coef": 0.0,
       "clip": 0.2, "log_std_init": -1.386, "use_sde": False, "sde_freq": 8, "pi": [256, 256], "vf": [512, 512], "act": "relu"}

PROFILES = {
    "oscar": {"backend": "cpu", "envs": 1024, "threads": 8, "torch_threads": 2, "device": "mps", "qos": False, "caffeinate": True,
              "mem_gb": 12.0, "ckpt_s": 300, "eval_every": 5e6, "eval_per_cell": 6, "eval_envs": 512, "sync_s3": False},
    "cloud": {"backend": "cpu", "envs": 2048, "threads": 24, "torch_threads": 6, "device": "cpu", "qos": False, "caffeinate": False,
              "mem_gb": 48.0, "ckpt_s": 300, "eval_every": 1e7, "eval_per_cell": 2, "eval_envs": 256, "sync_s3": True},
    "gpu": {"backend": "mjx", "envs": 16384, "threads": 1, "torch_threads": 8, "device": "cuda", "qos": False, "caffeinate": False,
            "mem_gb": 64.0, "ckpt_s": 300, "eval_every": 5e7, "eval_per_cell": 4, "eval_envs": 1024, "sync_s3": True},
}
S3 = "s3://sp2-artifacts-967512079054/rl/runs"
BACKENDS = ("cpu",)  # the env backends built (rl/env.py); "mjx" is the gpu profile's, not built (rl/backend.py)


# options of the arms removed after RL round 1, with the value that meant "off" (an old config carrying it loads)
REMOVED = {"algo": "ppo", "caps": None, "noise_beta": None, "expo": 1.0, "std_head": False, "target_entropy": "auto"}


def resolve(profile: str, config: dict | None = None, overrides: dict | None = None) -> dict:
    """The profile, then the PPO defaults, the run's config file and the command line on top."""
    if profile not in PROFILES:
        raise ValueError(f"profile {profile!r}: one of {sorted(PROFILES)}")
    out = {"profile": profile, **PROFILES[profile], **PPO, "steps": 1e8, "seed": 0, "episode_s": 10.0, "action": "delta", "tilt": None}
    out.update(config or {})
    out.update({k: v for k, v in (overrides or {}).items() if v is not None})
    gone = {k: out[k] for k in REMOVED if k in out and out[k] != REMOVED[k]}
    if gone:  # a closed arm's setting would silently train or resume as plain PPO (docs/rl.md, round 1)
        raise ValueError(f"removed options {gone}: closed in RL round 1 (tag archive/rl-round1/main-docs)")
    if out["backend"] not in BACKENDS:  # not a silent single-thread CPU run (rl/env.py reads no backend)
        raise NotImplementedError(f"backend {out['backend']!r} is not built (rl/backend.py); built: {BACKENDS}")
    return out
