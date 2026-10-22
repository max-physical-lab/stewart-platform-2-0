"""PPO on the full-pose Balance env with the curriculum's teacher; one stack, three profiles (rl/profiles.py).

    uv run --group rl python -m rl.train --profile oscar --run design/out/rl/runs/r1 [--config cfg.json] [--steps 2e8]
    uv run --group rl python -m rl.train --resume design/out/rl/runs/r1        # any machine: the run dir says it all
    sh tools/lane.sh 32 uv run --group rl python -m rl.train --profile cloud --run design/out/rl/runs/r2

Each iteration: the teacher's levels (rl/teacher.py over the oracle-labelled bank, rl/bank.py, the held-out family
removed), overlapped PPO (rl/overlap.py), episode stats and the teacher's state to TensorBoard and progress.jsonl,
a checkpoint every ckpt_s (rl/run.py), the benchmark (rl/frontier.py: regret against the causal oracle, paired
with the LQR yardstick and hold-level, measured once, and survival per causal-margin bin) every eval_every
env-steps; the actor
with the lowest validation regret (rl/regret.py; the evaluation levels, never trained on, less the held-out family:
that one is the test) is
<run>/actor.json. On oscar the process re-executes itself under
`caffeinate -i` (and with `qos`, `taskpolicy -c utility nice -n 10`) (darwin only; SP2_RL_WRAPPED marks the re-executed one).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import resource
import sys
import time
from pathlib import Path

import numpy as np
import torch as th

from . import diag, law as L
from .bank import OUT as BANK, load as load_bank
from .env import PoseEnv
from .disturb import FAMILIES
from .frontier import BINS, EVAL_PER_CELL, HELD_OUT, RES_LQR, evalset, report, run as frontier_run
from .overlap import AdaptiveLR, LinearLR, OverlapPPO
from .policy import Actor
from .profiles import S3, resolve
from .regret import paired, scores
from .run import Run
from .sb3 import AsymPolicy, Vec, actor_weights, zero_head
from .teacher import Teacher


def _wrap(cfg: dict, argv: list[str]) -> None:
    if (cfg["qos"] or cfg["caffeinate"]) and sys.platform == "darwin" and not os.environ.get("SP2_RL_WRAPPED"):
        os.environ["SP2_RL_WRAPPED"] = "1"
        cmd = ((["caffeinate", "-i"] if cfg["caffeinate"] else []) + (["taskpolicy", "-c", "utility", "nice", "-n", "10"]
               if cfg["qos"] else []) + [sys.executable, "-m", "rl.train", *argv])
        os.execvp(cmd[0], cmd)


def _rss_gb() -> float:
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / (1 << 30) if sys.platform == "darwin" else r / (1 << 20)


class Loop:
    """on_iteration: logs, checkpoints, the frontier."""

    def __init__(self, run: Run, cfg: dict, env: PoseEnv, vec: Vec, teacher: Teacher, law: dict, ev, ev_mc, ev_fam):
        self.run, self.cfg, self.env, self.vec, self.teacher, self.law = run, cfg, env, vec, teacher, law
        self.ev, self.ev_mc, self.ev_fam = ev, ev_mc, ev_fam
        self.t0, self.last_ckpt, self.wall0 = time.time(), time.time(), 0.0
        self.next_eval, self.best = cfg["eval_every"], -np.inf  # best: −(validation regret)
        self.lqr: dict | None = None
        self.lqrn: dict | None = None  # the LQR at its native rate (rl/frontier.py RES_LQR): the headline's (the strongest)
        self.env_kw = {"action": cfg.get("action", "pose"), "tilt": cfg.get("tilt"), "hold": cfg.get("hold", "zoh"),
                       "policy_hz": cfg.get("policy_hz", 100), "enc": cfg.get("enc", True),
                       "expo": cfg.get("expo", 1.0), "obs_bias": cfg.get("obs_bias", True), "pivot_frame": cfg.get("pivot_frame", False)}
        self.drng = np.random.default_rng(0)  # diagnostics' subsample only (not part of the run's state)

    def state(self, model) -> dict:
        return {"teacher": self.teacher.state(), "env_rng": self.env.rng.bit_generator.state, "torch_rng": th.get_rng_state(),
                "steps": model.num_timesteps, "wall": self.wall0 + time.time() - self.t0, "next_eval": self.next_eval,
                "best": self.best, "lr": getattr(model.lr_schedule, "lr", None)}

    def load(self, st: dict) -> None:
        self.teacher.load(st["teacher"])
        self.env.rng.bit_generator.state = st["env_rng"]
        th.set_rng_state(st["torch_rng"])
        self.wall0, self.next_eval, self.best = st["wall"], st["next_eval"], st["best"]

    def __call__(self, model) -> None:
        eps, self.vec.episodes = self.vec.episodes, []
        wall = self.wall0 + time.time() - self.t0
        row = {"steps": model.num_timesteps, "wall_s": round(wall, 1), "rss_gb": round(_rss_gb(), 2),
               "m_star": self.teacher.m_star, **{f"lam_{i}": float(v) for i, v in enumerate(self.teacher.lam)}}
        if eps:
            cat = {k: np.concatenate([e[k] for e in eps]) for k in eps[0]}
            row.update({"episodes": int(len(cat["id"])), "survival": float(cat["survived"].mean()),
                        "margin": float(cat["margin"].mean()), "ret": float(cat["ret"].mean()), "load": float(cat["load"].mean()),
                        "len": float(cat["len"].mean()), **diag.sources(cat)})
        row.update({**diag.train_scalars(model), **diag.terms(self.env)})
        if self.cfg.get("algo", "ppo") == "ppo":
            row.update(diag.rollout(model, self.env.box, self.drng))
        self.run.log("progress", row, model.num_timesteps)
        if model.num_timesteps >= self.next_eval:
            self.next_eval += self.cfg["eval_every"]
            self.frontier(model)
        if time.time() - self.last_ckpt >= self.cfg["ckpt_s"]:
            self.run.save(model, self.state(model))
            self.last_ckpt = time.time()

    def frontier(self, model) -> None:
        if self.cfg.get("algo", "ppo") == "sac":
            from .sac import actor_weights as sac_weights
            act = Actor(*sac_weights(model), law=self.law["inputs"], out="tanh", hz=self.env.hz, hold=self.env_kw["hold"], enc=self.env_kw["enc"],
                        action=self.env_kw["action"], tilt=self.env_kw["tilt"], expo=self.env_kw["expo"],
                        obs_bias=self.env_kw["obs_bias"], pivot=self.env.pivot if self.env_kw["pivot_frame"] else None)
        else:
            act = Actor(*actor_weights(model), law=self.law["inputs"], hz=self.env.hz, hold=self.env_kw["hold"], enc=self.env_kw["enc"],
                        action=self.env_kw["action"], tilt=self.env_kw["tilt"], expo=self.env_kw["expo"],
                        obs_bias=self.env_kw["obs_bias"], pivot=self.env.pivot if self.env_kw["pivot_frame"] else None)
        srv = frontier_run(lambda env: act, self.ev, self.law, self.cfg["threads"], self.cfg["eval_envs"], **self.env_kw)
        c = report(self.ev_mc, srv.result, self.ev_fam)
        val = (self.ev_fam & (1 << FAMILIES.index(HELD_OUT))) == 0  # selection: unseen levels of the trained families
        rv = scores(self.ev_mc[val], srv.result[val, 0], srv.result[val, 1], srv.result[val, 2], BINS)["regret"]
        row = {"steps": model.num_timesteps, "regret": c["regret"]["mean"], "regret_ci": c["regret"]["ci"],
               "regret_val": rv["mean"], "area": c["area"], "rms_mm": c["rms_mm"],
               **{f"rms_{k}": v for k, v in c["rms_classes"].items()}, "damage": c["infeasible_damage_mm"],
               **{f"bin_{r['bin'][0]:g}": r["survival"] for r in c["bins"]},
               **{f"regret_{r['bin'][0]:g}": r["mean"] for r in c["regret_bins"]},
               **{f"fam_{k}": v["survival"] for k, v in c["family"].items()}}
        if self.lqr is not None:
            d = paired(self.ev_mc, c["levels"], self.lqr)
            row.update({"rl_minus_lqr": d["mean"], "rl_minus_lqr_ci": d["ci"], "rl_minus_lqr_iqm": d["iqm"],
                        "p_rl_better": d["better"],
                        **{f"rl_minus_lqr_{k}": v["mean"] for k, v in d["classes"].items()}})
        if self.lqrn is not None:
            d = paired(self.ev_mc, c["levels"], self.lqrn)
            row.update({"rl_minus_lqrn": d["mean"], "rl_minus_lqrn_ci": d["ci"], "p_rl_better_lqrn": d["better"],
                        **{f"rl_minus_lqrn_{k}": v["mean"] for k, v in d["classes"].items()}})
        self.run.log("frontier", row, model.num_timesteps)
        print(json.dumps(row), flush=True)
        if rv["mean"] is not None and -rv["mean"] > self.best:  # the lowest validation regret
            self.best = -rv["mean"]
            act.save(self.run.path / "actor.json")


def train_pool(lv, mc: np.ndarray, pool_mc=None) -> np.ndarray:
    """The bank indices the teacher draws from: never the benchmark's (rl/frontier.py evalset at EVAL_PER_CELL, which
    rl/ars.py also avoids); pool_mc [lo, hi) an ablation's mc range (None: open)."""
    pool = np.setdiff1d(np.arange(len(lv)), evalset(lv, mc, EVAL_PER_CELL, np.random.default_rng(7)))
    if pool_mc:
        lo, hi = pool_mc
        lo, hi = -np.inf if lo is None else lo, np.inf if hi is None else hi
        pool = pool[(mc[pool] >= lo) & (mc[pool] < hi)]
        if not len(pool):
            raise ValueError(f"pool_mc {pool_mc}: no bank level in it")
    return pool


def main(argv=None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--profile", default="oscar")
    ap.add_argument("--config", type=Path)
    ap.add_argument("--run", type=Path)
    ap.add_argument("--resume", type=Path)
    ap.add_argument("--steps", type=float)
    ap.add_argument("--envs", type=int)
    ap.add_argument("--threads", type=int)
    ap.add_argument("--torch-threads", type=int)
    ap.add_argument("--seed", type=int)
    ap.add_argument("--bank", help="the level bank (default design/out/rl/bank.npz)")
    a = ap.parse_args(argv)
    path = a.resume or a.run or (L.LAW.parent / "runs" / time.strftime("%Y%m%d-%H%M%S"))
    over = {"steps": a.steps, "envs": a.envs, "threads": a.threads, "torch_threads": a.torch_threads, "seed": a.seed,
            "bank": a.bank}
    pre = json.loads((path / "config.json").read_text()) if (path / "config.json").exists() else None
    cfg = pre or resolve(a.profile, json.loads(a.config.read_text()) if a.config else None, over)
    _wrap(cfg, argv)
    law = L.load()
    lv, m, bank_hash = load_bank(Path(cfg["bank"]) if cfg.get("bank") else BANK, law)  # refused unless labelled under this law
    run = Run(path, cfg, {"law": law["inputs"], "bank": bank_hash}, S3 if cfg["sync_s3"] else None)
    th.set_num_threads(cfg["torch_threads"])
    if cfg["eval_per_cell"] > EVAL_PER_CELL:
        raise ValueError(f"eval_per_cell {cfg['eval_per_cell']} > {EVAL_PER_CELL}: its levels would be in the training pool")
    ei = evalset(lv, m[:, 1], cfg["eval_per_cell"], np.random.default_rng(7))  # inside the benchmark's (nested)
    pool = train_pool(lv, m[:, 1], cfg.get("pool_mc"))
    key = f"{bank_hash}:{hashlib.sha256(pool.tobytes()).hexdigest()[:16]}"  # the teacher's state is per pool index
    teacher = Teacher(lv.take(pool), m[pool], float(law["plate"]["radius"]), cfg["seed"], cfg["episode_s"], hold_out=(HELD_OUT,),
                      mix=cfg.get("mix"), key=key)
    env = PoseEnv(cfg["envs"], law, seed=cfg["seed"], nthread=cfg["threads"], episode_s=cfg["episode_s"], teacher=teacher,
                  action=cfg.get("action", "pose"), tilt=cfg.get("tilt"), hold=cfg.get("hold", "zoh"),
                  policy_hz=cfg.get("policy_hz", 100), reward=cfg.get("reward"),
                  enc=cfg.get("enc", True), expo=cfg.get("expo", 1.0), obs_bias=cfg.get("obs_bias", True),
                  pivot_frame=cfg.get("pivot_frame", False))
    vec = Vec(env)
    loop = Loop(run, cfg, env, vec, teacher, law, lv.take(ei), m[ei, 1], lv.family[ei])
    base = run.path / "frontier_baselines.json"
    stamp = {"law": law["inputs"], "bank": bank_hash, "eval": hashlib.sha256(np.asarray(ei, np.int64).tobytes()).hexdigest()[:16]}
    if base.exists() and json.loads(base.read_text()).get("stamp") != stamp:
        raise RuntimeError(f"{base} is of other levels or labels ({json.loads(base.read_text()).get('stamp')}, now {stamp})")
    if not base.exists():  # the yardsticks on the same levels and draws, once per run
        from .baselines import LQR, Hold
        out = {}
        nat = {"lqr_native": (lambda env: Hold(), RES_LQR)}  # the LQR as the host runs it (800 Hz): the headline's yardstick
        for name, (mk, kw) in {"lqr": (LQR, {}), "hold": (lambda env: Hold(), {}), **nat}.items():
            srv = frontier_run(mk, loop.ev, law, cfg["threads"], cfg["eval_envs"], **kw)
            out[name] = report(loop.ev_mc, srv.result, loop.ev_fam)
        base.write_text(json.dumps({**out, "stamp": stamp}, indent=1))
        print(json.dumps({k: v["regret"] for k, v in out.items()}), flush=True)
    loop.lqr = json.loads(base.read_text())["lqr"].get("levels")  # the pairing's other side (same levels, draws)
    loop.lqrn = json.loads(base.read_text()).get("lqr_native", {}).get("levels")
    if loop.lqrn is None:
        print(f"warning: {base} predates lqr_native: no pairing against it (delete it to recompute)", flush=True)
    ck = run.checkpoint()
    if cfg.get("algo", "ppo") == "sac":
        from stable_baselines3 import SAC

        from .sac import Every, make
        model = SAC.load(ck[0], env=vec, device=cfg["device"]) if ck is not None else make(cfg, vec)
        if ck is not None:
            loop.load(ck[1])
        model.learn(int(cfg["steps"]) - (model.num_timesteps if ck is not None else 0), callback=Every(loop),
                    reset_num_timesteps=ck is None)
        run.save(model, loop.state(model))
        loop.frontier(model)
        return
    if ck is not None:
        model = OverlapPPO.load(ck[0], env=vec, device=cfg["device"], custom_objects={"policy_class": AsymPolicy})
        loop.load(ck[1])
    else:
        model = OverlapPPO(AsymPolicy, vec, n_steps=cfg["n_steps"], batch_size=cfg["batch"], n_epochs=cfg["epochs"],
                           learning_rate=cfg["lr"], gamma=cfg["gamma"], gae_lambda=cfg["gae_lambda"], clip_range=cfg["clip"],
                           ent_coef=cfg["ent_coef"], vf_coef=0.5, max_grad_norm=0.5, seed=cfg["seed"], verbose=0, device=cfg["device"],
                           use_sde=cfg.get("use_sde", False), sde_sample_freq=cfg.get("sde_freq", -1),
                           policy_kwargs={"log_std_init": cfg["log_std_init"], "act": cfg["act"], "pi": cfg["pi"], "vf": cfg["vf"],
                                          "std_head": cfg.get("std_head", False)})
    if cfg.get("noise_beta"):  # colored exploration (an ablation): β 1 pink
        from .colored import Colored
        model.colored = Colored(cfg["envs"], 2 if cfg.get("action") == "tilt" else 6, cfg["noise_beta"], seed=cfg["seed"])
    if ck is None and cfg.get("action") in ("res", "res_aw"):  # the residual starts at the LQR (rl/residual.py)
        zero_head(model.policy)
    model.std_floor, model.caps, model.std_anneal = cfg.get("std_floor"), cfg.get("caps"), cfg.get("std_anneal")
    model.critic_warmup = float(cfg.get("critic_warmup", 0.0))  # value-only updates first (rl/overlap.py)
    if cfg.get("kl_target"):  # SB3's load rebuilds lr_schedule: a resumed run takes its lr from the loop's state
        model.lr_schedule = AdaptiveLR((ck[1].get("lr") if ck is not None else None) or cfg["lr"], cfg["kl_target"])
    elif cfg.get("lr_decay"):  # lr → 0 linearly over lr_decay env-steps (set from the step count: resumes exactly)
        model.lr_schedule = LinearLR(cfg["lr"], cfg["lr_decay"])
    model.learn_overlapped(int(cfg["steps"]), on_iteration=loop, reset=ck is None)
    run.save(model, loop.state(model))
    loop.frontier(model)


if __name__ == "__main__":
    main()
