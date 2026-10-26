"""A live session on the simulated machine: serve after serve on one host, its learners carried (rally/bench.py --session N).

rally/trial.py runs one rally on a fresh host; the live host (host/rallylive.py) keeps one `Rally` for the mode's whole stay,
so its camera noise, the mount's tilt, the landing's bias, the wall's place and e_w, the κ and level fits all go from
rally to rally (docs/rally.md §4.13). This runs the same: the machine of seed `seed` (one draw), `n` serves, one
host. A serve begins when the host is idle again (the ball taken out of the world, the filter forgotten: the pages'
"remove" then Serve / the Pitcher's drop); a rally that ends on a drive limit ends the session (the live host's drive
trip powers the machine down). Per serve one row as a lone rally's, `serve` its index; the host's counters are per serve
(`reset_stats`), what it has learned at the serve's end is in the row (`noise`, `tilt_deg`, `bias`, …).
"""

from __future__ import annotations

import gc

import numpy as np

from balance.wall import Wall
from catching.worlderr import NOMINAL

from .orbit import Setup
from .trial import RSPEC, WARMUP, PER_HIT, MAX_HITS, Runner, Rally, RallySpec, rally_once, set_lift, setup

STALL = 10.0  # s: a serve's time cap besides PER_HIT a hit (rally/trial.py: 30): one that has not reached `max_hits` by it is stalled
REARM = 3.0  # s: the longest the host is given to forget a ball taken away
SETTLE = 0.25  # s at home before the next serve (the host's WARMUP is the first's)


def reset_stats(rally: Rally) -> None:
    """The host's run counters (plans, fallbacks, tick times …) zeroed: the next serve's metrics are its own. Nothing the host
    decides on reads them (only deltas inside one call)."""
    st = rally.stats
    for k, v in st.items():
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            st[k] = type(v)(0)
        elif hasattr(v, "clear"):
            v.clear()
    for k in getattr(rally.flight, "rest_stats", {}):
        rally.flight.rest_stats[k] = 0


def idle(rally: Rally) -> bool:
    return rally.flight.x is None and rally.strike is None and rally.pending is None and rally.approach is None


def rearm(p, runner: Runner, rally: Rally) -> bool:
    """The ball out of the world and the host waiting for the next one -> whether it got there within REARM."""
    p.park_ball()
    t1 = p.t + REARM
    while p.t < t1 and not idle(rally):
        runner.advance(p.t + 0.05)
    runner.advance(p.t + SETTLE)
    return idle(rally)


def serve_xy(seed: int, k: int, first) -> tuple[float, float]:
    """Serve k's offset from the plate's center (mm): the first is the machine draw's, the others N(0, 15 mm) as it is."""
    if k == 0:
        return (float(first[0]), float(first[1]))
    x = np.random.default_rng([seed, 33, k]).normal(0.0, 15.0, 2)
    return (float(x[0]), float(x[1]))


def run(setup_: Setup, n: int, ball: str = "tennis", truth=None, wall: Wall | None = None, camera=None,
        spec: RallySpec = RSPEC, seed: int = 0, level=(0.0, 0.0), first=(0.0, 0.0), max_hits: int = MAX_HITS,
        planner: str = "tick", gate: bool = True, world=NOMINAL, lift: float = 1.0, hold: float = 0.0) -> list[dict]:
    """`n` serves on one machine and one host -> a result per serve (rally/trial.py run's)."""
    p, runner, rally = setup(setup_, ball, truth, wall, camera, spec, seed, level, planner, world)
    set_lift(p, lift)
    outs: list[dict] = []
    try:
        runner.advance(p.t + rally.spec.rise + WARMUP)
        dur = STALL + PER_HIT * max_hits
        for k in range(n):
            if k:
                if not rearm(p, runner, rally):
                    outs.append({"hits": 0, "end": "not idle", "serve_n": k})
                    break
            reset_stats(rally)
            out, _ = rally_once(p, runner, rally, setup_, wall or setup_.wall, serve_xy(seed, k, first), max_hits, dur, False,
                                gate, hold)
            out["serve_n"] = k
            if out["end"] == "time" and out["hits"] < max_hits:
                out["end"] = "stalled"  # (a ball rattling on the plate: no hit for the whole cap, a failure, not a censored run)
            outs.append(out)
            if out["end"] == "drive limit":
                break
    finally:
        gc.unfreeze()
    return outs
