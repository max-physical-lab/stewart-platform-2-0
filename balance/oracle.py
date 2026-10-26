"""Screens with an oracle estimator: what the loop would do if the balancer read the ball's true state.

`--est truth` gives the balancer the plant's own ball (position and velocity on the plate, now: no camera delay, noise or
filter lag; bias 0, no sustained load) in place of the filter's estimate. The controller, its limits and the machine are
untouched, so the difference to `--est kf` is the most an estimator could ever buy with this law, and with `--ctl` (higher
gains: `e=7,v=140,a=700`) how far the law itself goes once the estimate is free. A bound, not a design: the camera cannot
see the ball between frames, and no filter reads a kick before the frame that shows it.

    uv run python -m balance.oracle sens [--est kf|truth] [--ctl k=v,…] [--seeds 3] [--freq 0.5,1,2,4,8] [-j N]
    uv run python -m balance.oracle case --case wind|kick|offset|level|shake [--freq 2] --v 1.2,1.3 [--dirs +x,+y] [--seeds 3] [--est …] [--ctl …]
    uv run python -m balance.oracle mc[--est kf|truth] [-n 200] [--ctl …] [--kf …] [--latency lo:hi] [--noise lo:hi] [-j N]
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from dataclasses import replace

from .control import overrides
from .estimator import BallKF

_plant: dict = {"p": None, "on": False}


class OracleKF(BallKF):
    """The filter still runs (its history, the load test and the frames' bookkeeping are as before); `state()` is the plant's."""

    def state(self) -> dict:
        s = super().state()
        p = _plant["p"]
        if not _plant["on"] or p is None or not s["ok"] or not p.placed:
            return s
        b = p.ball_state()
        load = p.push[:2] / (p.ball.mass * (1 + p.ball.k)) * 1e3  # mm/s²: a finger or wind on the ball, in the (level) plate's frame
        return {**s, "pos": b["pos"][:2].copy(), "vel": b["vel"][:2].copy(), "bias": load}


def install(est: str, cam: str = "") -> None:
    """In this process, Balance reads `est` (kf: as shipped; truth: the plant's ball) — the plant of every Live and Trial built after."""
    from host import live, modes
    from . import loop, sensor
    _plant["on"] = est == "truth"
    _plant["cam"] = overrides(cam)  # CameraSpec fields of every Live's camera (Trial's carry their own: montecarlo --latency/--noise)
    if _plant.get("hooked"):
        return
    _plant["hooked"] = True
    modes.BallKF = OracleKF  # pyright: ignore[reportAttributeAccessIssue]
    init, post = live.Live.__init__, loop.Trial.__post_init__

    def live_init(self, *a, **k):
        init(self, *a, **k)
        _plant["p"] = self.plant

    def trial_post(self):
        post(self)
        _plant["p"] = self.plant

    drawn = sensor.Sensor.drawn.__func__

    def drawn_cam(cls, plant, rng, spec=None):
        return drawn(cls, plant, rng, replace(sensor.CameraSpec() if spec is None else spec, **_plant["cam"]))

    sensor.Sensor.drawn = classmethod(drawn_cam)  # pyright: ignore[reportAttributeAccessIssue]
    live.Live.__init__ = live_init  # pyright: ignore[reportAttributeAccessIssue]
    loop.Trial.__post_init__ = trial_post  # pyright: ignore[reportAttributeAccessIssue]


def _init(est: str, ctl: str, kf: str, cam: str = "") -> None:
    from host import limits as L
    from . import montecarlo as M
    install(est, cam)
    L._init({}, ctl, kf, "golf", "lagged")
    M._init(ctl, kf)


def _sens(job) -> tuple:
    from host import limits as L
    f, seed = job
    return f, seed, float(L.sensitivity(f, seed))


def _case(job) -> dict:
    from host import limits as L
    case, v, d, seed, f = job
    if case == "shake":  # the ladder's plate case (host/limits.py PLATE: 3 s of f Hz, then at rest), not ball_trial's in-band-while-shaking
        from host import battery as B, trial as T
        ref = T.reference("balance", seed, B.HORIZON, "golf")
        r = T.trial("balance", {"kind": "shake", "T": 3.0, "f": f, "size": v, "dir": [*L._unit(L.DIRS[d]), 0.0]}, seed, ref, ball_name="golf")["metrics"]
        return {"case": case, "v": v, "dir": d, "seed": seed, "survived": r["survived"], "settle": None, "max_mm": float(r.get("max_mm", 0) or 0),
                "steady_rms_mm": 0.0, "tilt_deg": 0.0, "fell": not r["survived"]}
    return {"case": case, "v": v, "dir": d, "seed": seed, **L.ball_trial(case, v, L.DIRS[d], seed, shake=f)}


def _mc(job) -> dict:
    from . import montecarlo as M
    return M.trial(job)


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("what", choices=("sens", "mc", "case"))
    ap.add_argument("--case", default="wind")
    ap.add_argument("--v", default="1.2")
    ap.add_argument("--dirs", default="+x,+y,-x,-y")
    ap.add_argument("--est", default="kf", choices=("kf", "truth"))
    ap.add_argument("--ctl", default="")
    ap.add_argument("--kf", default="")
    ap.add_argument("--cam", default="", help="CameraSpec fields of the live camera (sens, case), k=v,k=v: noise_px=0,latency=0.03")
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--freq", default="0.5,1,2,4,8")
    ap.add_argument("-n", type=int, default=200)
    ap.add_argument("--latency", default="10:40")
    ap.add_argument("--noise", default="0.2:1.0")
    ap.add_argument("-j", type=int, default=4)
    ap.add_argument("-o", "--out", type=Path, default=None)
    a = ap.parse_args()
    with ProcessPoolExecutor(a.j, initializer=_init, initargs=(a.est, a.ctl, a.kf, a.cam)) as ex:
        if a.what == "sens":
            jobs = [(float(f), s) for f in a.freq.split(",") for s in range(1, a.seeds + 1)]
            rows = list(ex.map(_sens, jobs))
            out = {}
            for f in sorted({r[0] for r in rows}):
                v = [r[2] for r in rows if r[0] == f]
                out[f] = v
                print(f"S({f:g} Hz) worst {max(v):.3f} median {np.median(v):.3f}  {np.round(v, 3).tolist()}", flush=True)
            res = {"est": a.est, "ctl": a.ctl, "kf": a.kf, "S": out}
        elif a.what == "case":
            jobs = [(a.case, float(v), d, sd) for v in a.v.split(",") for d in a.dirs.split(",") for sd in range(1, a.seeds + 1)]
            jobs = [(*j, float(a.freq.split(",")[0])) for j in jobs]  # a shake's frequency (the first of --freq)
            rows = list(ex.map(_case, jobs))
            for r in rows:
                print(f"{r['case']} v={r['v']:g} {r['dir']} seed {r['seed']}: survived {r['survived']} settle {r['settle']} max {r['max_mm']:.1f} "
                      f"rms {r['steady_rms_mm']:.2f} tilt {r['tilt_deg']:.2f} fell {r['fell']}", flush=True)
            res = {"est": a.est, "ctl": a.ctl, "kf": a.kf, "rows": rows}
        else:
            from . import montecarlo as M
            rng = np.random.default_rng(0)
            jobs = [(i, *M.draw(rng, M.span(a.latency), M.span(a.noise))) for i in range(a.n)]
            trials = list(ex.map(_mc, jobs))
            res = M.result(a.n, 0, a.ctl, a.kf, trials)
            print(f"{sum(not t['lost'] and t['settle'] is not None for t in trials)}/{a.n} settle", flush=True)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(res))


if __name__ == "__main__":
    main()
