"""The multi-rate plant (balance/multirate.py) against the single-rate one: each check of the plant
at macro 1 and at macro K, side by side, every metric with its tolerance.

    uv run python -m balance.mrvalidate [--macro 5] [-j N] [-o design/out/multirate] [--only a,b]

Each case runs in a process of its own with SP2_MACRO set (balance/plant.py MACRO, the plants'
default) and prints its metrics as JSON (`--case NAME`). Cases:
- validate: balance/validate.py (the platform against the rigid model per scenario, roll, bounce, rest)
  and the moving-plate ball (tests/test_balance_plant.py's): the tests' own thresholds;
- fidelity: balance/fidelity.py's impacts (e, contact time, depth; rigid face, plate, parts);
- sim: mech/sim.py sway and fast (rate 800, skew 1): tracking error, torque statistics;
- catch: catching/trial.py, a 100 mm drop at (20, 0), seeds 1–6;
- battery: host/battery.py's ladders in Balance, the quick ladder (3 rungs, no bisection), seeds 1–3: each rung;
- shake: the Disturb shake in Balance (host/trial.py, the live session's code), 5 m/s² 3 s, seeds 1–6.
A metric holds when |new − old| ≤ max(rel·|old|, abs) (TOL by its name's last part) — over seeds, their
medians, the tolerance at least the old seeds' half range — or, for a check with a reference of its own,
the new value is within it (`judge`). -> OUT/report.json, report.md.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "design" / "out" / "multirate"
# metric suffix: (relative, absolute) tolerance on |new − old|: the model's own uncertainty there
TOL = {"impulse": (0.05, 1e-3), "mm": (0.05, 0.02), "deg": (0.05, 0.01), "e": (0.0, 0.02), "ms": (0.05, 0.02), "depth": (0.05, 0.01),
       "rel": (0.0, 0.005), "drift": (0.0, 0.02), "torque": (0.05, 0.002), "rough": (0.10, 0.0), "load": (0.05, 0.01),
       "settle": (0.15, 0.05), "flag": (0.0, 0.0), "v": (0.10, 5.0), "frac": (0.0, 0.01), "rad": (0.05, 2e-4)}


def _validate() -> dict:
    from host.host import Follow, Host  # noqa: PLC0415
    from host.machine import SimMachine  # noqa: PLC0415
    from host.runner import Runner  # noqa: PLC0415

    from .ball import BALLS  # noqa: PLC0415
    from .plant import Plant  # noqa: PLC0415
    from .validate import SCENARIOS, bounce, cross_check, rest, roll  # noqa: PLC0415
    out = {}
    for s in SCENARIOS:
        r = cross_check(s)
        for k, ax in enumerate(("x", "y", "z", "roll", "pitch", "yaw")):
            out[f"cross {s} {ax} err_{'mm' if k < 3 else 'deg'}"] = r["err_max"][k]
    for b in BALLS:
        r = roll(b)
        out[f"roll {b} a/analytic-1 rel"] = r["a"] / r["want"] - 1
        out[f"bounce {b} e"] = bounce(b)["e"]
        out[f"rest {b} drift"] = rest(b)["drift"]
    p = Plant("golf")  # tests/test_balance_plant.py test_ball_state_follows_a_moving_plate
    host = Host(p.rig)
    host.mode = Follow(lambda t: [0, 0, 0, 8 * np.sin(2 * np.pi * 3 * t), 0, 0])  # pyright: ignore[reportAttributeAccessIssue]  # Host.mode is typed by its first value
    run, rows, at = Runner(host, SimMachine(p)), [], []
    p.place_ball((40, 25))
    while p.t < 0.4:
        run.step()
        if p.t > 0.25:
            rows.append(p.ball_state())
            at.append((p.t, p._lag() == 0))
    pos, vel = np.array([r["pos"] for r in rows]), np.array([r["vel"] for r in rows])
    fd = (pos[2:] - pos[:-2]) / (2 * p.m.opt.timestep)
    t, b = np.array([a[0] for a in at]), np.flatnonzero([a[1] for a in at])  # b: MuJoCo's own states
    fb = (pos[b[2:]] - pos[b[:-2]]) / (t[b[2:]] - t[b[:-2]])[:, None]
    assert p.ball is not None
    w, r = np.array([s["spin"] for s in rows]), p.ball.radius * 1e3
    slip = np.abs(np.column_stack([w[:, 1] * r, -w[:, 0] * r]) - vel[:, :2]).max()
    vmax = np.abs(vel).max()
    out["follow fd-vel frac"] = float(np.abs(fb - vel[b[1:-1]]).max() / vmax)  # the test: < 0.01, at d's states
    out["follow fd-vel, every DT frac"] = float(np.abs(fd - vel[1:-1]).max() / vmax)  # within macros: reads extrapolated
    out["follow slip frac"] = float(slip / vmax)  # the test: < 0.02 (+ 1 mm/s)
    out["follow vmax v"] = float(vmax)
    return out


def _fidelity() -> dict:
    from .ball import BALLS  # noqa: PLC0415
    from .fidelity import PARTS, SPEEDS, TARGETS, face, part, plate  # noqa: PLC0415
    out = {}
    for b in BALLS:
        for v in SPEEDS[b]:
            for name, fn in (("face", face), ("plate", plate)):
                r = fn(b, v)
                out[f"{name} {b} {v} m/s e"], out[f"{name} {b} {v} m/s time_ms"] = r["e"], r["time_ms"]
                out[f"{name} {b} {v} m/s depth"] = r["depth_mm"]
        for tg in TARGETS:
            for v in PARTS[b]:
                r = part(b, tg, v)
                out[f"part {b} {tg} {v} m/s depth"], out[f"part {b} {tg} {v} m/s out_v"] = r["depth_mm"], 1e3 * r["v_normal_out"]
    return out


def _sim() -> dict:
    from host.dynamics import Dynamics  # noqa: PLC0415
    from mech.sim import ASSETS, simulate  # noqa: PLC0415
    rig = json.loads((ASSETS / "rig.json").read_text())
    home, out = json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"], {}
    for name in ("sway", "fast"):
        res = simulate(rig, home, name, {"rate": 800.0, "skew": 1.0}, Dynamics(rig))
        log = [r for r in res["log"] if r["t"] >= 0]
        e = np.abs(np.array([r["pose"] for r in log]) - np.array([r["target"] for r in log]))
        q = np.abs(np.array([r["q"] for r in log]) - np.array([r["qTarget"] for r in log]))
        for k, ax in enumerate(("x", "y", "z", "roll", "pitch", "yaw")):
            u = "mm" if k < 3 else "deg"
            out[f"{name} track {ax} max_{u}"], out[f"{name} track {ax} rms_{u}"] = e[:, k].max(), np.sqrt((e[:, k] ** 2).mean())
        out[f"{name} crank follow max_rad"] = q.max()
        st = res["stats"]
        out[f"{name} peak torque"], out[f"{name} peak load"] = st["peakTorque"], st["peakLoad"]
        out[f"{name} dtau/dt rms rough"] = st["torqueRateRms"]
    return out


def _catch(seed: int) -> dict:
    from catching.trial import run  # noqa: PLC0415
    m, _ = run({"xy": [20, 0], "height": 100, "v": [0, 0, 0]}, "golf", seed=seed)
    keys = {"lost": "flag", "touches": "flag", "holds": "flag", "tripped": "flag", "land_v_rel": "v", "hop": "mm",
            "settle": "settle", "follow_err_deg": "deg", "r_end": "mm", "first_impulse": "impulse"}
    return {f"catch {k} {u}": (float(m[k]) if m.get(k) is not None else None) for k, u in keys.items()}


def _metrics(prefix: str, r: dict) -> dict:
    m, u = r["metrics"], {"survived": "flag", "peakMm": "mm", "peakDeg": "deg", "settle": "settle", "ballMaxMm": "mm"}
    return {f"{prefix} {k} {u[k]}": (None if m[k] is None else float(m[k])) for k in u}


def _battery(seed: int, i: int) -> dict:
    """Ladder i in Balance, the quick one (3 rungs from its start, ×STEP, no bisection)."""
    from host import trial as T  # noqa: PLC0415
    from host.battery import HORIZON, LADDERS, STEP  # noqa: PLC0415
    from host.kinds import Refused  # noqa: PLC0415
    name, (base, field, x, top, _) = list(LADDERS.items())[i]
    ref, out = T.reference("balance", seed, HORIZON), {}
    for _ in range(3):
        try:
            r = T.trial("balance", {**base, field: round(float(x), 6)}, seed, ref)
        except Refused:
            break
        out.update(_metrics(f"{name} @{x:g}", r))
        if not r["metrics"]["survived"] or x >= top:
            break
        x = min(top, x * STEP)
    return out


def _shake(seed: int) -> dict:
    """The Disturb panel's table shake (host/kinds.py), at 5 m/s² for 3 s, in Balance."""
    from host import trial as T  # noqa: PLC0415
    from host.battery import HORIZON  # noqa: PLC0415
    return _metrics("shake 5 m/s² 3 s", T.trial("balance", {"kind": "shake", "T": 3.0, "size": 5.0}, seed,
                                               T.reference("balance", seed, HORIZON)))


# case: (function, its jobs' arguments); a case with several seeds is judged on their spread
SEEDS = (1, 2, 3, 4, 5, 6)
CASES = {"validate": (_validate, [()]), "fidelity": (_fidelity, [()]), "sim": (_sim, [()]),
         "catch": (_catch, [(k,) for k in SEEDS]), "shake": (_shake, [(k,) for k in SEEDS]),
         "battery": (_battery, [(k, i) for k in SEEDS[:3] for i in range(9)])}
REFERENCE = {"follow fd-vel frac": 0.01, "follow slip frac": 0.02}  # the test's own bound: the new value within it
INFO = {"follow fd-vel, every DT frac"}  # reported, not judged: a read's ≤ 1 µm jump at a macro's end over 2 DT


def _child(case: str, args: tuple, macro: int) -> dict:
    env = {**os.environ, "SP2_MACRO": str(macro)}
    r = subprocess.run([sys.executable, "-m", "balance.mrvalidate", "--case", case, "--args", json.dumps(list(args))],
                       cwd=ROOT, env=env, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"{case}{args} @ macro {macro}: {r.stderr[-2000:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def _tol(name: str, old: float) -> float:
    rel, ab = TOL[name.rsplit(" ", 1)[-1].split("_")[-1]]
    return max(rel * abs(old), ab)


def judge(name: str, old: list, new: list) -> tuple[bool, str]:
    """One metric over a case's seeds (one value: a deterministic case): its median against the old
    median, within the metric's tolerance or, over several seeds, the old seeds' own spread (half their
    range: the runs differ only in the machine's draws — camera noise, clocks, USB)."""
    if any(v is None for v in old + new):
        return old == new, "same"
    if len(old) > 1 and name.endswith("flag"):
        return abs(sum(new) - sum(old)) <= 1, "count ±1"
    mo, mn = float(np.median(old)), float(np.median(new))
    if name in INFO:
        return True, "info"
    if name in REFERENCE:
        return mn <= REFERENCE[name], f"≤ {REFERENCE[name]:g}"
    if "cross" in name:  # the plant against the rigid model: the test's max(1 % of the amplitude, FLOOR)
        ab = 0.02 if name.endswith("mm") else 0.01
        return mn <= max(mo, 0.0) + ab, f"≤ old + {ab:g}"
    tol, how = _tol(name, mo), "±max({:g}·old, {:g})".format(*TOL[name.rsplit(" ", 1)[-1].split("_")[-1]])
    if len(old) > 1:
        spread = (max(old) - min(old)) / 2
        how += f" or ±{spread:.3g} (seeds' half range)"
        tol = max(tol, spread)
    return abs(mn - mo) <= tol, how


def main() -> None:
    ap = argparse.ArgumentParser(description="the multi-rate plant against the single-rate one")
    ap.add_argument("--case", choices=list(CASES))
    ap.add_argument("--args", default="[]")
    ap.add_argument("--macro", type=int, default=5)
    ap.add_argument("-j", type=int, default=2)
    ap.add_argument("--only", default=",".join(CASES))
    ap.add_argument("-o", "--out", type=Path, default=OUT)
    a = ap.parse_args()
    if a.case:
        got = CASES[a.case][0](*json.loads(a.args))
        print(json.dumps({k: (None if v is None else float(v)) for k, v in got.items()}), flush=True)
        return
    cases = a.only.split(",")
    jobs = [(c, args, k) for c in cases for args in CASES[c][1] for k in (1, a.macro)]
    with ThreadPoolExecutor(a.j) as ex:
        got = list(ex.map(lambda j: _child(*j), jobs))
    vals: dict = {}  # (case, metric, macro) -> values over the seeds
    for (c, _, k), res in zip(jobs, got):
        for name, v in res.items():
            vals.setdefault((c, name, k), []).append(v)
    rows, bad = [], 0
    for (c, name, k), old in vals.items():
        if k != 1:
            continue
        new = vals.get((c, name, a.macro), [])
        ok, tol = judge(name, old, new) if len(new) == len(old) else (False, "missing")
        bad += not ok
        med = (lambda v: None if any(x is None for x in v) else float(np.median(v)))  # noqa: E731
        rows.append({"case": c, "metric": name, "old": med(old), "new": med(new), "n": len(old), "tol": tol, "ok": ok,
                     "old_all": old, "new_all": new})
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "report.json").write_text(json.dumps({"macro": a.macro, "rows": rows}, indent=1))
    fmt = lambda x: "—" if x is None else f"{x:.4g}"  # noqa: E731
    md = [f"| case | metric | n | macro 1 | macro {a.macro} | tolerance | ok |", "|---|---|---|---|---|---|---|"]
    md += [f"| {r['case']} | {r['metric']} | {r['n']} | {fmt(r['old'])} | {fmt(r['new'])} | {r['tol']} | "
           f"{'✓' if r['ok'] else '✗'} |" for r in rows]
    (a.out / "report.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))
    print(f"{len(rows) - bad}/{len(rows)} within tolerance -> {a.out}")


if __name__ == "__main__":
    main()
