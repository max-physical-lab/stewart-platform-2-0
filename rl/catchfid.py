"""G1 gate 1, fidelity: the hand-coded Catch as the policy in the RL env and in the full plant, on the same draws.

The rows are the frontier's throws (catching/frontier.py: golf and ping-pong, vh 500 and 1000 mm/s inbound ψ 180; h 100,
300, 1000, 2000 × r 0, 40, 80, 120 × φ 0, 30, `n` draws each: the machine's seed, camera latency and noise, the hidden
level, e, μ, Cd). Both sides take a draw's own world (truth ball, latency, noise, level, release); what differs is the
machine under the planner: the plant's firmware, buses, USB, drives and closed-chain model against the env's reduced drive
and camera. Out per trial: the plant's `lost` (a catch past the drives' limits is not one) and the env's `success`.
`report`: the outcome agreement rate, each side's catch rate (Wilson 95 %) and their paired difference (bootstrap 95 %).
`--reseed k` reruns the plant with other machine seeds (the same world): the plant's own disagreement with itself, the
ceiling for any other model's agreement with it.

    sh tools/lane.sh -m 1 3 uv run python -m rl.catchfid plant -o OUT.json [--n 4] [--balls golf pingpong] [--vh 500 1000]
    sh tools/lane.sh -m 1 3 uv run python -m rl.catchfid env PLANT.json -o OUT.json
    uv run python -m rl.catchfid report PLANT.json ENV.json [PLANT2.json]
"""

from __future__ import annotations

import argparse
import json
import math
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np

H, R, PHI = [100.0, 300.0, 1000.0, 2000.0], [0.0, 40.0, 80.0, 120.0], [0.0, 30.0]


def rows(balls, vhs, n: int, seed: int, reseed: int = 0) -> list[dict]:
    from catching.frontier import jobs

    out = []
    for vh in vhs:
        for c in jobs(balls, H, R, PHI, n, seed):
            out.append({**c, "vh": vh, "psi": 180.0, "seed": c["seed"] + 7919 * reseed})
    return out


def plant_one(c: dict) -> dict:
    from catching.frontier import trial

    m = trial(("default", c))
    return {"c": c, "lost": bool(m["lost"]), "why": m.get("violated") or ([m["error"]] if "error" in m else []),
            "rpm_max": m.get("rpm_max"), "load_max": m.get("load_max"), "follow": m.get("follow_err_deg"), "rest": m.get("rest")}


def env_chunk(args: tuple) -> list[dict]:
    from balance.ball import BALLS
    from catching.frontier import release
    from host.machine import RPM_MAX

    from . import law as L
    from .catchenv import CatchEnv
    from .catchplan import PlannerPolicy
    from .dr import DRSpec

    cs, seed, capture, shielded = args
    n = len(cs)
    from catching.machine import wait_z

    from catching.shield import Shield

    law = L.load()
    wait = np.asarray(law["base"], float).copy()
    wait[2] = wait_z()
    # the plant's planner has no shield: a pose past a joint's stop stalls its drive (flag mode: left as it is, the episode ends after SAT_S)
    # (`shielded`: the planner through the policy's shield instead: what the shield alone costs it, the shield tax)
    env = CatchEnv(num_envs=n, law=law, dr=DRSpec(on=False), seed=seed, policy_hz=800, episode_s=4.0, shield=Shield(wait, flag=not shielded), capture=capture)
    truths = []
    for c in cs:
        b = BALLS[c["ball"]]
        truths.append(replace(b, restitution=b.restitution + c["de"], mu=b.mu * c["mu"], cd=b.cd * c["cd"]))
    draws = {"latency": np.array([c["latency"] for c in cs]), "noise_px": np.array([c["noise_px"] for c in cs]),
             "level": np.array([c["level"] for c in cs], float)}
    cases = []
    for c in cs:
        r = release(c)
        cases.append({"ball": c["ball"], "xy": r["xy"], "h": r["height"], "v": r["v"]})
    env.reset_cases(cases, truths, draws)
    env.nexp[:] = 0.0  # the plant's camera exposes at the release
    pol = PlannerPolicy([c["ball"] for c in cs], env.top)
    pol.preroll()
    out: list[dict | None] = [None] * n
    for k in range(env.steps_max):
        poses = pol.act(k / 800.0, env)
        _, _, done, _, info = env.step_pose(poses)
        if "episode" in info:
            ep = info["episode"]
            for j, i in enumerate(info["final_idx"].tolist()):
                if out[i] is None:
                    out[i] = {"success": bool(ep["success"][j]), "why": int(ep["why"][j]), "rpm_max": float(ep["rpm_max"][j]), "steps": int(ep["len"][j])}
        if all(o is not None for o in out):
            break
    del RPM_MAX
    return [{"c": c, **(o or {"success": False, "why": -1})} for c, o in zip(cs, out)]


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return float("nan"), float("nan")
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return c - h, c + h


def paired(a: np.ndarray, b: np.ndarray, reps: int = 4000, seed: int = 0) -> tuple[float, float, float]:
    """mean(a) − mean(b) in points and its paired bootstrap 95 % CI."""
    d = a.astype(float) - b.astype(float)
    rng = np.random.default_rng(seed)
    bs = d[rng.integers(len(d), size=(reps, len(d)))].mean(1)
    return 100 * d.mean(), 100 * np.percentile(bs, 2.5), 100 * np.percentile(bs, 97.5)


def key(c: dict) -> tuple:
    return (c["ball"], c["vh"], c["h"], c["r"], c["phi"], c["i"])


def caught(r: dict, rest: bool) -> bool:
    """A plant trial's catch: not lost; with `rest`, also at rest by the end (catching/trial.py quality: the env's capture)."""
    return not r["lost"] and (not rest or r.get("rest") is not None)


def report(plant: list[dict], env: list[dict], plant2: list[dict] | None = None, rest: bool = False) -> list[str]:
    e = {key(r["c"]): r for r in env}
    out = []
    groups: dict = {}
    for r in plant:
        if key(r["c"]) in e:
            groups.setdefault((r["c"]["ball"], r["c"]["vh"]), []).append(r)
    groups["all"] = [r for g in list(groups.values()) for r in g]
    groups["plant: no limit hit"] = [r for r in groups["all"] if not r["why"]]  # where the plant's drives held: the env's drive is not in question
    groups["plant: limit hit"] = [r for r in groups["all"] if r["why"]]  # saturation / following / speed / trip: the plant's `lost` there
    p2 = {key(r["c"]): r for r in plant2} if plant2 else {}
    for g, rs in groups.items():
        p = np.array([caught(r, rest) for r in rs])
        s = np.array([e[key(r["c"])]["success"] for r in rs])
        n = len(rs)
        lo, hi = wilson(int(p.sum()), n), wilson(int(s.sum()), n)
        d, dl, dh = paired(s, p)
        line = (f"{str(g):22} n {n:3} agree {100 * (p == s).mean():5.1f} %  plant {100 * p.mean():5.1f} [{100 * lo[0]:.1f}, {100 * lo[1]:.1f}]  "
                f"env {100 * s.mean():5.1f} [{100 * hi[0]:.1f}, {100 * hi[1]:.1f}]  env−plant {d:+5.1f} [{dl:+.1f}, {dh:+.1f}] "
                f"(+{int((s & ~p).sum())} −{int((~s & p).sum())})")
        if p2:
            q = np.array([caught(p2[key(r["c"])], rest) for r in rs if key(r["c"]) in p2])
            pp = np.array([caught(r, rest) for r in rs if key(r["c"]) in p2])
            line += f"  | plant vs plant(reseed) agree {100 * (q == pp).mean():5.1f} %"
        out.append(line)
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("plant")
    a.add_argument("--n", type=int, default=4)
    a.add_argument("--balls", nargs="+", default=["golf", "pingpong"])
    a.add_argument("--vh", type=float, nargs="+", default=[500.0, 1000.0])
    a.add_argument("--seed", type=int, default=0)
    a.add_argument("--reseed", type=int, default=0)
    a.add_argument("-j", type=int, default=3)
    a.add_argument("-o", type=Path, required=True)
    b = sub.add_parser("env")
    b.add_argument("plant", type=Path, help="a plant run's file: its draws are replayed")
    b.add_argument("-j", type=int, default=3)
    b.add_argument("--chunk", type=int, default=32)
    b.add_argument("--capture", action="store_true", help="the env's episode ends at capture (training's), scored at rest")
    b.add_argument("--shielded", action="store_true", help="the planner through the policy's shield (the shield tax), not flag mode")
    b.add_argument("-o", type=Path, required=True)
    c = sub.add_parser("report")
    c.add_argument("plant", type=Path)
    c.add_argument("env", type=Path)
    c.add_argument("plant2", type=Path, nargs="?")
    c.add_argument("--rest", action="store_true", help="a plant catch must also be at rest by the end (against an env run with --capture)")
    x = ap.parse_args(argv)
    if x.cmd != "report":
        x.o.parent.mkdir(parents=True, exist_ok=True)
    if x.cmd == "plant":
        todo = rows(x.balls, x.vh, x.n, x.seed, x.reseed)
        with ProcessPoolExecutor(x.j) as ex:
            res = list(ex.map(plant_one, todo, chunksize=1))
        x.o.write_text(json.dumps(res))
    elif x.cmd == "env":
        cs = [r["c"] for r in json.loads(x.plant.read_text())]
        chunks = [(cs[i:i + x.chunk], i, x.capture, x.shielded) for i in range(0, len(cs), x.chunk)]
        with ProcessPoolExecutor(x.j) as ex:
            res = [r for part in ex.map(env_chunk, chunks) for r in part]
        x.o.write_text(json.dumps(res))
    else:
        print("\n".join(report(json.loads(x.plant.read_text()), json.loads(x.env.read_text()),
                               json.loads(x.plant2.read_text()) if x.plant2 else None, x.rest)))


if __name__ == "__main__":
    main()
