"""G2's real score: a policy through the host path in the FULL plant against the hand-coded planner, paired on frontier draws.

Rows (docs/catching-frontier.md): vh 500 ψ 180, vh 1000 ψ 180, vh 500 ψ 90, golf and ping-pong; each the frontier's h 100–2000 ×
r 0–120 × φ 0/30 points × n draws (catching/frontier.py jobs: the machine's seed, camera latency and noise, the hidden level
× LEVEL_SCALE as the frontier's throw rows (bring-up calibrated), e, μ, Cd). `run` plays each draw with the planner (catching/frontier.py trial, the live
Catch) or with an actor (rl/catchmode.py: the planner plus the actor's residual, shielded) on catching/trial.py's plant; per trial:
caught (the plant's `lost`), at rest by the end, the loss's cause (catching/compare.py cause: limit, off the plate, no contact,
hopping), and for an actor the shield's audit (every sent pose: one the shield would move again, or past the table's cap, is a violation), the
sent tilted poses replayed on the exact meshes (catching/posecheck.py's check: colliding or unreachable is a violation) and the
wrapper's per-tick wall time; for both, |plate − setpoint| (tracking, E's measure). `report`: per row the catch rates, actor − planner (paired bootstrap 95 %), wins − losses, the
causes, the violations and the tick cost.

    sh tools/lane.sh -m 1 6 uv run python -m rl.catcheval run [--actor A.json] -n 4 -j 6 -o OUT.json
    uv run python -m rl.catcheval report PLANNER.json ACTOR.json
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROWS = ((500.0, 180.0), (1000.0, 180.0), (500.0, 90.0))
H, R, PHI = [100.0, 300.0, 1000.0, 2000.0], [0.0, 40.0, 80.0, 120.0], [0.0, 30.0]


def draws(n: int, seed: int, rows=ROWS, balls=("golf", "pingpong"), level_scale: float | None = None) -> list[dict]:
    """The frontier's draws for the rows; the hidden level × level_scale (default the env's LEVEL_SCALE: the frontier's throw rows')."""
    from catching.frontier import jobs

    from .catchenv import LEVEL_SCALE

    ls = LEVEL_SCALE if level_scale is None else level_scale
    return [{**c, "vh": vh, "psi": psi, "level": [ls * x for x in c["level"]]} for vh, psi in rows for c in jobs(list(balls), H, R, PHI, n, seed)]


def tracked(kind: type) -> type:
    """The mode, its sent setpoints kept per tick (t, pose): the tracking statistics' commanded side."""

    class Tracked(kind):
        def pose(self, t, host):
            out = super().pose(t, host)
            self.__dict__.setdefault("sent_log", []).append((t, np.array(out, float)))
            return out

    return Tracked


def tracking(sent: list, plate: list, level) -> dict:
    """|plate − setpoint| per plant step after the release (E's measure: |Δxyz| + 150·|Δangle| rad; the plate's tilt less the hidden
    level), the setpoint the last one sent by then: p50, p90, p99, max (mm) and the share over E = 1.5 mm."""
    if not sent or not plate:
        return {}
    ts = np.array([t for t, _ in sent])
    S = np.array([x for _, x in sent])
    e = []
    for t, q in plate:
        i = int(np.searchsorted(ts, t, side="right")) - 1
        if i < 0:
            continue
        d = q - S[i]
        d[3:5] -= level
        e.append(np.linalg.norm(d[:3]) + 150 * np.radians(np.linalg.norm(d[3:])))
    e = np.array(e)
    return {"p50": float(np.median(e)), "p90": float(np.percentile(e, 90)), "p99": float(np.percentile(e, 99)), "max": float(e.max()),
            "over_E": float((e > 1.5).mean())}


def one(job: tuple) -> dict:
    actor, c = job
    from catching.compare import cause
    from catching.frontier import release
    from catching.posecheck import _space
    from catching.trial import run
    from catching.variants import VARIANTS
    from dataclasses import replace

    from balance.ball import BALLS
    from balance.sensor import CameraSpec
    from host.catchspec import CatchSpec

    from .catchmode import residual_catch

    kind = tracked(VARIANTS["default"]().catch if actor is None else residual_catch(actor, audit=True))
    b = BALLS[c["ball"]]
    truth = replace(b, restitution=b.restitution + c["de"], mu=b.mu * c["mu"], cd=b.cd * c["cd"])
    cam = CameraSpec(latency=c["latency"], noise_px=c["noise_px"], noise_d_px=c["noise_px"])
    live: list = []
    plate: list = []

    def on_step(p, mode, t0) -> None:
        if not live:
            live.append(mode)
        plate.append((p.t, np.array(p.pose(), float)))

    try:
        m, _ = run(release(c), c["ball"], truth, cam, spec=CatchSpec(), seed=c["seed"], level=tuple(c["level"]), duration=4.0, catch=kind,
                   on_step=on_step)
    except (ValueError, RuntimeError) as e:
        m = {"lost": True, "error": f"{type(e).__name__}: {e}"}
    out = {"c": c, "lost": bool(m["lost"]), "rest": m.get("rest"), "cause": cause(m), "violated": m.get("violated", []),
           "track": tracking(getattr(live[0], "sent_log", []), plate, np.asarray(c["level"], float)) if live else {}}
    if actor is not None and live:
        mode = live[0]
        s = _space()
        coll, pairs = 0, Counter()
        for _, p in mode.poses:
            s["P"].reset()
            r = s["P"].solve(p)
            names = [f"{x['a']}|{x['b']}" for x in s["C"].check(s["place"].pose_state(r))["collisions"]] if r.ok else ["unreachable"]
            coll += bool(names)
            pairs.update(names)
        ts = np.array(mode.stats["rl_tick_s"]) * 1e6
        out.update({"checked": len(mode.poses), "shield_viol": int(mode.stats["rl_shield_viol"]), "colliding": int(coll), "pairs": dict(pairs),
                    "clip_ticks": int(mode.stats["rl_clip_ticks"]),
                    "tick_us": [float(np.median(ts)), float(np.percentile(ts, 99)), float(ts.max())] if ts.size else None})
    return out


def key(c: dict) -> tuple:
    return (c["ball"], c["vh"], c["psi"], c["h"], c["r"], c["phi"], c["i"])


def report(base: list[dict], new: list[dict], reps: int = 4000) -> list[str]:
    from .catchfid import wilson

    b = {key(r["c"]): r for r in base}
    rng = np.random.default_rng(0)
    lines = []
    groups: dict = {}
    for r in new:
        if key(r["c"]) in b:
            groups.setdefault(f"vh {r['c']['vh']:g} ψ {r['c']['psi']:g}", []).append(r)
    groups["all"] = [r for g in list(groups.values()) for r in g]
    for g, rs in groups.items():
        x = np.array([not b[key(r["c"])]["lost"] for r in rs], float)
        y = np.array([not r["lost"] for r in rs], float)
        d = y - x
        bs = d[rng.integers(len(d), size=(reps, len(d)))].mean(1)
        lo, hi = wilson(int(y.sum()), len(y))
        ca, cb = Counter(r["cause"] for r in rs), Counter(b[key(r["c"])]["cause"] for r in rs)
        lines.append(f"{g:16} n {len(rs):4}  planner {100 * x.mean():5.1f}  actor {100 * y.mean():5.1f} [{100 * lo:.1f}, {100 * hi:.1f}]  "
                     f"Δ {100 * d.mean():+5.1f} [{100 * np.percentile(bs, 2.5):+.1f}, {100 * np.percentile(bs, 97.5):+.1f}]  "
                     f"+{int((d > 0).sum())} −{int((d < 0).sum())}")
        lines.append(f"{'':16} causes actor {dict(ca.most_common())} | planner {dict(cb.most_common())}")
    for name, rs in (("planner", base), ("actor", new)):
        tr = [r["track"] for r in rs if r.get("track")]
        if tr:
            lines.append(f"{name} |plate − setpoint| (E measure, mm): median over trials p50 {np.median([x['p50'] for x in tr]):.2f}, "
                         f"p99 {np.median([x['p99'] for x in tr]):.1f}; worst max {max(x['max'] for x in tr):.1f}; ticks over E "
                         f"{100 * np.mean([x['over_E'] for x in tr]):.1f} %")
    a = [r for r in new if "checked" in r]
    if a:
        tk = np.array([r["tick_us"] for r in a if r["tick_us"]])
        lines.append(f"actor audit: {sum(r['checked'] for r in a)} sent tilted poses replayed, shield violations {sum(r['shield_viol'] for r in a)}, "
                     f"colliding/unreachable {sum(r['colliding'] for r in a)} in {sum(bool(r['colliding']) for r in a)} trials; clipped ticks "
                     f"{sum(r['clip_ticks'] for r in a)}; wrapper µs/tick median {np.median(tk[:, 0]):.0f}, p99 {np.median(tk[:, 1]):.0f}, "
                     f"max {tk[:, 2].max():.0f}")
    return lines


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--actor", type=str, default=None, help="rl/catchtrain.py actor.json (none: the planner)")
    r.add_argument("-n", type=int, default=4)
    r.add_argument("--seed", type=int, default=0)
    r.add_argument("--rows", default="500:180,1000:180,500:90")
    r.add_argument("--level-scale", type=float, default=None, help="the hidden level × this (default rl/catchenv.py LEVEL_SCALE; 1: G1's)")
    r.add_argument("-j", type=int, default=4)
    r.add_argument("-o", type=Path, required=True)
    p = sub.add_parser("report")
    p.add_argument("base", type=Path)
    p.add_argument("new", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "run":
        rows = tuple(tuple(map(float, x.split(":"))) for x in a.rows.split(","))
        todo = draws(a.n, a.seed, rows, level_scale=a.level_scale)
        a.o.parent.mkdir(parents=True, exist_ok=True)
        with ProcessPoolExecutor(a.j) as ex:
            res = list(ex.map(one, [(a.actor, c) for c in todo], chunksize=1))
        a.o.write_text(json.dumps(res))
        ok = np.mean([not x["lost"] for x in res])
        print(f"{len(res)} trials, caught {100 * ok:.1f} %  -> {a.o}")
    else:
        print("\n".join(report(json.loads(a.base.read_text()), json.loads(a.new.read_text()))))


if __name__ == "__main__":
    main()
