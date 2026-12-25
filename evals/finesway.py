"""Fine sway probe: the asked tilt's 15-58 Hz content, quick simulator against the served emulator.

    uv run python -m evals.finesway quick F1 0 [--rate 200]
    uv run python -m evals.finesway served F1 0 [--scale 1]

One JSON line a run: `signature` band numbers plus finer tilt bands (deg/s of tilt rate, mdeg of tilt),
the tick spacing of the recorded tilt series, and on a served tape the aim age and whether its ticks ran late.
"""

from __future__ import annotations

import argparse
import json
import sys
import time

import numpy as np

from control.balltests import program
from evals import scenarios, simgap
from hw.ball import BALLS

BANDS = ((1, 3), (3, 6), (6, 15), (15, 40), (25, 40), (40, 58), (58, 100))


def bands(tick: np.ndarray, tilt: np.ndarray) -> dict | None:
    """Tilt-rate and tilt rms in each band, read at simgap's 200 Hz as its sway numbers are."""
    if len(tick) < 200 or tick[-1] <= tick[0]:
        return None
    grid = np.arange(tick[0], tick[-1], 1 / simgap.RATE)
    x = np.column_stack([np.interp(grid, tick, c) for c in tilt.T])
    fr, pr = simgap._spectrum(np.gradient(x, 1 / simgap.RATE, axis=0), 1 / simgap.RATE)
    f, p = simgap._spectrum(x, 1 / simgap.RATE)
    rate, tm = {}, {}
    for a, b in BANDS:
        rate[f"{a}_{b}"] = round(float(np.sqrt(pr[(fr >= a) & (fr < b)].sum())), 4)
        tm[f"{a}_{b}"] = round(float(np.sqrt(p[(f >= a) & (f < b)].sum()) * 1000), 3)
    return {"rate_deg_s": rate, "tilt_mdeg": tm}


def spaced(tick: np.ndarray) -> dict:
    """Tick spacing stats (ms) of a recorded tilt series."""
    d = np.diff(tick) * 1e3
    if not len(d):
        return {}
    return {
        "n": int(len(tick)),
        "dt_med_ms": round(float(np.median(d)), 3),
        "dt_p95_ms": round(float(np.percentile(d, 95)), 3),
        "dt_max_ms": round(float(d.max()), 3),
        "over_1.875ms_pct": round(float(np.mean(d > 1.875) * 100), 3),
    }


def quick(test: str, seed: int, rate: float | None) -> dict:
    """One ball test on the nominal quick machine (tennis believed and true, level plate)."""
    if rate is not None and rate != 800.0:
        from host.rules import plan as plan_mod
        from host.session import simtrial

        simtrial.check_rate = lambda _r: None
        plan_mod.check_rate = lambda _r: None
        init = simtrial.Trial.__init__

        def at_rate(self, plant, policy, *args, **kw):
            kw.setdefault("rate", float(rate))
            init(self, plant, policy, *args, **kw)

        simtrial.Trial.__init__ = at_rate
    p = program(test, seed)
    _, log = scenarios.run(
        {"kind": "test", "program": p, "level": (0.0, 0.0)},
        "tennis",
        seed=seed,
        truth=BALLS["tennis"],
    )
    tr = simgap.simulated(log, p)
    out: dict = {"how": "quick", "test": test, "seed": seed, "rate": rate or 800.0}
    try:
        out["signature"] = simgap.signature(tr)
    except ValueError as e:
        out["signature_error"] = str(e)
    out["asked"] = bands(tr.tick, tr.tilt)
    out["asked_ticks"] = spaced(tr.tick)
    if log["began"] is not None:
        on = simgap._cut(log["t"], log["began"], p.secs)
        out["plant_pose"] = bands(log["t"][on], log["pose"][on, 3:5])
    out["crank_ticks"] = spaced(np.asarray(log["crank_t"], float))
    return out


def _aim(run, win) -> dict | None:
    """Aim age percentiles on a tape window, and the median period between newer targets taken."""
    if run.aim_age_ms is None:
        return None
    tick = np.asarray(run.tick_t[win], float)
    age = np.asarray(run.aim_age_ms[win], float)
    ok = np.isfinite(age)
    tick, age = tick[ok], age[ok]
    if not len(age):
        return None
    at = np.flatnonzero(np.diff(age) < -0.1) + 1  # a newer target was taken at these ticks
    every = np.diff(tick[at]) * 1e3 if len(at) > 1 else np.zeros(0)
    return {
        "p25": round(float(np.percentile(age, 25)), 3),
        "med": round(float(np.median(age)), 3),
        "p75": round(float(np.percentile(age, 75)), 3),
        "p95": round(float(np.percentile(age, 95)), 3),
        "max": round(float(age.max()), 3),
        "zero_pct": round(float(np.mean(age < 0.05) * 100), 2),
        "target_every_med_ms": round(float(np.median(every)), 3) if len(every) else None,
        "target_every_p95_ms": round(float(np.percentile(every, 95)), 3) if len(every) else None,
    }


def _loop(doc) -> dict:
    """A tape's daemon-loop health and put-down time, or the reason it could not be read."""
    try:
        from bench.ballrun import ended_at
        from host.safety.ladder import loop_health

        return {
            "loop": loop_health((doc.end or {}).get("loop"), "emu").get("loop"),
            "ended_at": ended_at(doc.events),
        }
    except Exception as e:  # noqa: BLE001 - a probe reports, never hides, what it could not read
        return {"loop_error": str(e)}


def _recorded_row(file, radius: float, run, win) -> dict:
    """`signature` numbers of a served tape through simgap's reader, or the tape pose's bands."""
    try:
        _, tr = simgap.recorded(str(file), radius)
    except Exception as e:  # noqa: BLE001 - the tape pose bands below still say what the run asked
        pose = bands(np.asarray(run.tick_t[win], float), np.asarray(run.setpoint[win], float)[:, 3:5])
        return {"recorded_error": f"{type(e).__name__}: {e}", "tape_pose": pose}
    out: dict = {"asked": bands(tr.tick, tr.tilt), "asked_ticks": spaced(tr.tick)}
    try:
        out["signature"] = simgap.signature(tr)
    except ValueError as e:
        out["signature_error"] = str(e)
    return out


def _fk_row(file, run, win) -> dict:
    """Bands of the pose the sent cranks close on (FK), against the tape's setpoint pose."""
    try:
        from bench import inputs
        from kin.crank import CrankIK

        _, rig, _cam = inputs.of(str(file))
        ik = CrankIK(rig)
        pose = np.asarray(run.setpoint[win], float)
        fk = np.empty_like(pose)
        guess = pose[0].copy()
        for i, q in enumerate(np.asarray(run.sent[win], float)):
            if np.isfinite(q).all():
                try:
                    guess = ik.forward(q, guess)
                except ValueError:
                    pass
            fk[i] = guess
        return {"fk_sent": bands(np.asarray(run.tick_t[win], float), fk[:, 3:5])}
    except Exception as e:  # noqa: BLE001 - a probe reports, never hides, what it could not read
        return {"fk_error": f"{type(e).__name__}: {e}"}


def served(test: str, seed: int, scale: float) -> dict:
    """One ball test on a served emulator hub (this checkout's host, daemon and emulated board)."""
    from evals.agentbench.hub import Hub, free_port
    from evals.servedbalance import build_daemon
    from host.base.rigdata import PARK_POSE
    from host.served.runbundle import tape_file
    from host.tapes import tape as tape_mod
    from host.tapes.runlog import RunLog

    build_daemon()
    name = f"finesway{test}{seed}"
    radius = BALLS["tennis"].radius * 1000.0
    with Hub(free_port(), scale, ("--truth-ball", "tennis")) as hub:
        hub.do("power", "enable")
        hub.do("move", "--target", ",".join(f"{v:g}" for v in PARK_POSE))
        hub.do("sim", "place", "xy=0,0")
        wall0 = time.monotonic()
        said = hub.cli("mode", "balance", "--test", test, "--seed", str(seed), "--record", name, timeout=600.0)
        wall_s = time.monotonic() - wall0
        file = tape_file(name, hub.state_dir / "tapes")
        out: dict = {
            "how": "served",
            "test": test,
            "seed": seed,
            "scale": scale,
            "said_ok": said.get("ok"),
            "balance_wall_s": round(wall_s, 1),
        }
        if not file.is_file():
            return out | {"error": f"no recording: {said.get('error')}"}
        run, doc = RunLog.read_tape(file)
        kept = tape_mod.run_meta(doc.header).get("test") or {}
        t0, secs = kept.get("t0"), (kept.get("program") or {}).get("secs")
        win = (
            (run.tick_t >= t0) & (run.tick_t <= t0 + secs)
            if t0 is not None and secs
            else np.ones(len(run.tick_t), bool)
        )
        out["ticks"] = spaced(np.asarray(run.tick_t[win], float))
        out["tape_link_span_s"] = round(float(run.tick_t[-1] - run.tick_t[0]), 2) if len(run.tick_t) else None
        out["aim_age_ms"] = _aim(run, win)
        out |= _loop(doc)
        out |= _recorded_row(file, radius, run, win)
        out |= _fk_row(file, run, win)
        return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="evals.finesway", description=(__doc__ or "").split("\n")[0])
    sub = ap.add_subparsers(dest="do", required=True)
    for name in ("quick", "served"):
        s = sub.add_parser(name)
        s.add_argument("test")
        s.add_argument("seed", type=int)
    q = sub._name_parser_map["quick"]
    q.add_argument("--rate", type=float, default=None, help="host tick Hz (probe only; default 800)")
    s = sub._name_parser_map["served"]
    s.add_argument("--scale", type=float, default=1.0, help="link s per wall s")
    a = ap.parse_args(argv)
    row = quick(a.test, a.seed, a.rate) if a.do == "quick" else served(a.test, a.seed, a.scale)
    print(json.dumps(row), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
