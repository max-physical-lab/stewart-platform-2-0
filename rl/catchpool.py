"""A Catch vector env split over worker processes: each holds one batch env (rl/catchres.py ResEnv: its planners are per-env Python,
so the batch's steps run in parallel only across processes). The pool looks like the batch env to its user (rl/sb3.py Vec): num_envs,
the spaces, reset, step -> (obs, reward, terminated, truncated, info) with info's final_idx shifted to the pool's numbering and the
episode records (and per-env `label`s) concatenated; `call(name, *args)` runs a method in every worker (the curriculum's stage: `set_stage`).
"""

from __future__ import annotations

import multiprocessing as mp

import numpy as np


def _worker(conn, make, kw: dict) -> None:
    import os

    os.environ.setdefault("NUMBA_NUM_THREADS", "1")
    env = make(**kw)
    try:
        while True:
            cmd, arg = conn.recv()
            if cmd == "step":
                conn.send(env.step(arg))
            elif cmd == "reset":
                conn.send(env.reset(seed=arg))
            elif cmd == "call":
                name, args = arg
                conn.send(getattr(env, name)(*args))
            elif cmd == "get":
                conn.send(getattr(env, arg))
            elif cmd == "close":
                break
    finally:
        conn.close()


class Pool:
    def __init__(self, make, workers: int, kw: dict, seed: int = 0):
        """make(**kw, seed=…) builds one worker's batch env (a module-level callable: spawned processes import it)."""
        ctx = mp.get_context("spawn")
        self.conns, self.procs = [], []
        for w in range(workers):
            a, b = ctx.Pipe()
            p = ctx.Process(target=_worker, args=(b, make, {**kw, "seed": seed * 1000 + w}), daemon=True)
            p.start()
            self.conns.append(a)
            self.procs.append(p)
        for c in self.conns:
            c.send(("get", "num_envs"))
        self.sizes = [c.recv() for c in self.conns]
        self.offs = np.cumsum([0] + self.sizes)
        self.num_envs = int(self.offs[-1])
        self.conns[0].send(("get", "single_observation_space"))
        self.single_observation_space = self.conns[0].recv()
        self.conns[0].send(("get", "single_action_space"))
        self.single_action_space = self.conns[0].recv()
        self.conns[0].send(("get", "n_actor"))
        self.n_actor = self.conns[0].recv()

    def reset(self, seed: int | None = None):
        for w, c in enumerate(self.conns):
            c.send(("reset", None if seed is None else seed * 1000 + w))
        return np.concatenate([c.recv()[0] for c in self.conns]), {}

    def step(self, actions):
        for c, lo, hi in zip(self.conns, self.offs[:-1], self.offs[1:]):
            c.send(("step", np.asarray(actions[lo:hi])))
        parts = [c.recv() for c in self.conns]
        obs = np.concatenate([p[0] for p in parts])
        rew = np.concatenate([p[1] for p in parts])
        te = np.concatenate([p[2] for p in parts])
        tr = np.concatenate([p[3] for p in parts])
        info: dict = {}
        fo, fi, eps = [], [], []
        for p, lo in zip(parts, self.offs[:-1]):
            if "final_idx" in p[4]:
                fo.append(p[4]["final_obs"])
                fi.append(p[4]["final_idx"] + lo)
            if "episode" in p[4]:
                eps.append(p[4]["episode"])
        if fi:
            info["final_obs"], info["final_idx"] = np.concatenate(fo), np.concatenate(fi)
        if eps:
            info["episode"] = {k: np.concatenate([e[k] for e in eps]) for k in eps[0]}
        if all("label" in p[4] for p in parts):  # per env (rl/catchres.py imitate)
            info["label"] = np.concatenate([p[4]["label"] for p in parts])
        return obs, rew, te, tr, info

    def call(self, name: str, *args) -> list:
        for c in self.conns:
            c.send(("call", (name, args)))
        return [c.recv() for c in self.conns]

    def close(self) -> None:
        for c in self.conns:
            try:
                c.send(("close", None))
            except (BrokenPipeError, OSError):
                pass
        for p in self.procs:
            p.join(timeout=5)
