"""One rally of the bench (rally/bench.py's draws for `seed`) with every filter frame logged against the truth: the
estimate's tail diagnosed frame by frame (docs/rally.md §4.7, the snap that turned a bounce 41 ms early).

    sh tools/lane.sh -m 1.6 1 uv run python -m rally.trace 2033 300 [--planner model] [k=v …]
    uv run python -m rally.trace --report design/out/rally/trace_2033_model.pkl [--top 3]

Logged per frame (host/wallflight.py, its prior and posterior): the frame's time, frames since the bounce (n), walls,
restarts, the normalized innovation q (3 dof) and whether it lifted P, the prior's and posterior's state, the frame's
point and covariance diagonal; the truth at 1 kHz (the host's tick). The report: the strikes' incoming estimates
(rally/trial.py `est`), the filter's wall bounces against the truth's (a bounce taken more than EARLY s before the
ball's own is a false turn), and the worst strikes' last frames (the velocity error along the wall's normal, across
it, up).
"""

from __future__ import annotations

import argparse
import pickle
from dataclasses import replace
from pathlib import Path

import numpy as np

from balance.wall import Wall
from host import wallflight
from host.rallier import RSPEC

from . import draw, svprobe, trial
from .bench import AZ, D, H, OUT
from .orbit import Setup

EARLY = 0.0125  # s: a filter's wall bounce this long before the truth's (1.5 frames) is a false turn


def _patch(log: list) -> None:
    prior, apply = wallflight.WallFlight._prior, wallflight.WallFlight._apply_point

    def _prior(self, z, Rm):
        x0, P0, infl = self.x.copy(), self.P.copy(), self.inflated
        out = prior(self, z, Rm)
        nu = z - x0[:3]
        self._tr = dict(t=self.t, n=self.n, walls=self.walls, resets=self.resets, x0=x0, z=z.copy(), Rm=np.diag(out).copy(),
                        q=float(nu @ np.linalg.solve(P0[:3, :3] + out, nu)), infl=self.inflated > infl)
        return out

    def _apply(self, t, z, Rm):
        self._tr = None
        apply(self, t, z, Rm)
        rec = getattr(self, "_tr", None)
        if isinstance(rec, dict) and self.x is not None:
            rec.update(x1=self.x.copy(), P1=np.diag(self.P).copy(), walls1=self.walls)
            log.append(rec)

    wallflight.WallFlight._prior, wallflight.WallFlight._apply_point = _prior, _apply


def record(seed: int, hits: int, planner: str, kv: list[str]) -> Path:
    spec, over = {}, {}
    for it in kv:
        k, v = it.split("=", 1)
        (over if k in draw.OVER else spec)[k] = float(v)
    oracle = spec.pop("oracle", 0.0)  # (1: the noise learner primed with the camera's true noise: rally/svprobe.py)
    frames: list = []
    _patch(frames)
    wall = Wall(distance=D, azimuth=AZ)
    truth, cam, level, tw, serve = draw.ball_camera(seed, {}, wall)
    tw, world = draw.machine(seed, {}, tw, True)
    cam, tw, world = draw.over(seed, over, cam, tw, world, wall)
    st = Setup(wall, H)
    p, runner, rally = trial.setup(st, truth=truth, wall=tw, camera=cam, spec=replace(RSPEC, **spec), seed=seed,
                                   level=level, planner=planner, world=world)
    if oracle:
        svprobe.prime(rally, cam.noise_px, cam.noise_px * 5 / 3)
    tr, t_c = [], []
    reseed = rally._reseed
    rally._reseed = lambda st, host: (t_c.append(st.t_c), reseed(st, host))[1]  # (every strike's: `past` keeps a few)
    runner.on_tick.append(lambda _: tr.append((p.t, *(p.ball_state()[k].copy() for k in ("world", "world_vel")))))
    out, _ = trial._run(p, runner, rally, st, tw, serve, hits, 30 + trial.PER_HIT * hits, False)
    print(seed, planner, out["hits"], out["end"], f"px {cam.noise_px:.2f}", flush=True)
    path = OUT / f"trace_{seed}_{planner}.pkl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as fh:
        pickle.dump({"out": out, "frames": frames, "truth_t": np.array([r[0] for r in tr]),
                     "truth_x": np.array([r[1] for r in tr]), "truth_v": np.array([r[2] for r in tr]),
                     "nw": rally.flight.nw, "planner": planner, "seed": seed, "t0": p.t - out["t"],
                     "t_c": np.array(t_c)}, fh)
    return path


def report(path: str, top: int) -> None:
    with open(path, "rb") as fh:
        d = pickle.load(fh)
    nw, T = d["nw"], d["truth_t"]
    B = np.stack([nw, [-nw[1], nw[0], 0.0], [0.0, 0.0, 1.0]])  # (along the wall's normal, across it, up)

    def truth(t):
        i = int(np.clip(np.searchsorted(T, t), 1, len(T) - 1))
        a = (t - T[i - 1]) / (T[i] - T[i - 1])
        return [(1 - a) * d[k][i - 1] + a * d[k][i] for k in ("truth_x", "truth_v")]

    out, fr = d["out"], d["frames"]
    es = [(j, h["est"]) for j, h in enumerate(out["per_hit"]) if h.get("est")]
    vz = np.array([e["vz"] for _, e in es] or [np.nan])
    print(d["seed"], d["planner"], out["hits"], out["end"], "snapped", out.get("snapped"), "proposed", out.get("proposed"))
    print(f"est vz rms {np.sqrt((vz ** 2).mean()):.1f} max |{np.nanmax(np.abs(vz)):.0f}| mm/s; age ms p50 "
          f"{1e3 * np.median([e['age'] for _, e in es] or [np.nan]):.0f}")
    vn = d["truth_v"] @ nw
    tb = T[1:][(vn[:-1] < 0) & (vn[1:] >= 0)]  # the truth's wall bounces
    dts = []
    for f in fr:
        if f["walls1"] > f["walls"] and len(tb):
            dts.append(f["t"] - tb[np.argmin(np.abs(tb - f["t"]))])
    dts = np.array(dts)
    print(f"filter wall bounces {dts.size}: frame − truth ms p1/p50/p99 {np.round(1e3 * np.percentile(dts if dts.size else [np.nan], [1, 50, 99]), 1)}; "
          f"false turns (> {1e3 * EARLY:.1f} ms early) {(dts < -EARLY).sum()}")
    for j, e in sorted(es, key=lambda x: -abs(x[1]["vz"]))[:top]:
        print(f"--- hit {j}: est vz {e['vz']:.0f} cz {e.get('cz', np.nan):.0f} age {1e3 * e['age']:.0f} ms")
        tw = out["per_hit"][j]["t"] + d["t0"]  # (the hit's wall bounce; its strike, the contact before it)
        before = d["t_c"][d["t_c"] < tw]
        if not before.size:
            continue
        t_c = float(before.max())
        sel = [f for f in fr if t_c - 0.9 < f["t"] < t_c]
        for f in sel[-48:]:
            x, v = truth(f["t"])
            print(f"  {f['t'] - t_c:7.3f} n{f['n']:3d} w{f['walls']} q {f['q']:6.1f}{'*' if f['infl'] else ' '} "
                  f"v err {np.round(B @ (f['x1'][3:] - v))} p err {np.round(B @ (f['x1'][:3] - x), 1)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("seed", nargs="?", type=int)
    ap.add_argument("hits", nargs="?", type=int, default=300)
    ap.add_argument("kv", nargs="*")
    ap.add_argument("--planner", default="tick")
    ap.add_argument("--report")
    ap.add_argument("--top", type=int, default=3)
    a = ap.parse_args()
    if a.report:
        report(a.report, a.top)
        return
    report(str(record(a.seed, a.hits, a.planner, a.kv)), a.top)


if __name__ == "__main__":
    main()
