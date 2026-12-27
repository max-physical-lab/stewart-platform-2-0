"""What is this ball? Play with it for a minute and say: radius, k = I/(m r^2), centre-of-mass
offset, drag. The simulator study and the card.

    uv run python -m evals.ballid [--seeds 0-2] [--secs 60]     cards for drawn balls (simulated)
    uv run python -m evals.ballid --study 0-49 [--jobs 4]

The programme (`programme`): a 4 s wake circle of 62 mm at under 60 mm/s, then 60 s of rocking
(3-6 deg of tilt) in nine segments of 6-7 s - figure-8s and circles of different sizes, laps and turns,
one irregular - driven through Balance as a control/balltests.py Program whose path is a
control/reference.py Path (the only pose verbs of CLAUDE.md rule 10: a path the balancer follows). The
host believes in a tennis ball throughout. The wake is the ball rolling before the programme proper
begins: the path spirals out to 62 mm over its 3 s ramp, slow throughout, so a ball that friction
holds comes loose toward a point still slow and close (the push on it grows to what breaks it loose
within the ramp) instead of far behind a running path, which threw it across the plate.

Why this shape (Fisher information, D-optimal design as in robot payload identification: Swevers et
al., Optimal robot excitation and identification; Pintelon & Schoukens, System Identification):
k is told from the tilt's gain, the offset from a pull that turns with the ball (wavelength the
circumference), drag from a force that turns with the velocity, the level from a constant. One
circle at one speed confounds all four (the offset's regressor is collinear with the tilt's there -
the Fisher score of a plain circle is ~15x worse than a varied programme's, and measured single-run
k from ordinary path tests scattered -1.6..2 for one tennis ball). Varied directions, laps and
speeds (a figure-8's speed runs 0 to its max inside a lap) decorrelate the four; the tilt amplitude
is set by the acceleration cap (720 mm/s^2 of path acceleration per segment = 6.5 deg for the believed tennis
ball), the reach by the rail (path within 62 mm). A shorter fade
or a wider path threw a heavy ball off the plate at the fade's acceleration spike.

The study below measures it in simulation on drawn balls it was not tuned on: seeds 600-699 (the
range the first study used) and 700-899 (new balls).

The estimator is evals/ballidfit.py (instrumental variables on the commanded reference; Ljung,
closed-loop identification). This module is the programme, the study harness and the card. The words
"solid / thick shell of about x mm / thin shell" assume one homogeneous shell with nothing inside
(hw/ball.py `shell_k` inverted); the card says so.
"""

from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import sys
from dataclasses import replace

import numpy as np

from control.balltests import Program
from control.reference import Path, asks, path
from evals import ballidfit, machines
from evals.scenarios import run as play
from hw.ball import Ball, shell_k
from hw.ballsample import sample_ball

HOST_K = 0.55  # the tennis ball the host believes in (hw/ball.py BALLS["tennis"].k)
A_CAP = 720.0  # mm/s^2 of path acceleration per segment: (1+HOST_K)*A_CAP/G_MM of tilt = 6.5 deg;
# the fades between segments spike the asked acceleration briefly (tests/test_ballid.py pins the assembled
# numbers: peak tilt 6.5 deg inside a segment, far inside the certified cone)
REACH = 62.0  # mm: the path's farthest from the centre (the rail is at 120, control/balltests.py REACH_MM=100)
FADE = 3.0  # s: the blend between segments (a shorter fade's spike threw a heavy ball off the plate)
SPEED = 330.0  # mm/s: the path's fastest point
DURATIONS = (10.0, 20.0, 30.0, 60.0)
# (seconds, shape, size mm, lap s, turn rad, drawn): nine segments, 60 s. Every 20 s the mix repeats
# turned and resized, so even a 10 s prefix holds two shapes at two speeds.
WAKE = (4.0, "circle", REACH, 8.0, 0.0, 0)  # (seconds, shape, size mm, lap s, turn rad, drawn): the
# opening the ball rolls on before the programme proper: the path spirals out to REACH over the 3 s ramp at
# under 60 mm/s, so a ball that friction holds comes loose (the push on it grows to its breakaway within the
# ramp) while the point it is pushed toward is still slow and REACH away - never far behind a running path.
SEGMENTS = (
    (7.0, "figure8", 62.0, 2.6, 0.0, 0),
    (7.0, "circle", 48.0, 1.8, 0.0, 0),
    (6.0, "figure8", 54.0, 2.2, 1.57, 0),
    (7.0, "circle", 66.0, 2.4, 0.0, 0),
    (7.0, "figure8", 58.0, 2.3, 0.7, 0),
    (6.0, "irregular", 68.0, 6.0, 0.0, 4),
    (7.0, "figure8", 66.0, 2.8, 2.1, 0),
    (7.0, "circle", 52.0, 2.0, 0.0, 0),
    (6.0, "figure8", 50.0, 1.9, 1.3, 0),
)


def _seg_terms(shape, size, lap, turn, drawn):
    """One segment's curve terms, scaled so the segment meets the caps on its own (the blend of two
    capped curves stays capped, bar the fade's cross terms, which the assembled check below catches)."""
    probe = path(shape, size, lap, 3.0, max(20.0, 3 * lap), drawn, turn)
    a = asks(probe)
    s = min(1.0, A_CAP / a["accel"], REACH / a["reach"], SPEED / a["speed"])

    def down4(v: float) -> float:  # toward zero: rounding a scaled term up would pass the cap
        return math.copysign(math.floor(abs(v) * 1e4) / 1e4, v)

    return tuple((k, down4(x * s), down4(y * s)) for k, x, y in probe.terms)


def programme(secs: float = 60.0, seed: int = 0) -> Program:
    """The rocking programme of `secs` s as a ball-test Program (its path the Balancer follows)."""
    out = Path(_seg_terms(WAKE[1], WAKE[2], WAKE[3], WAKE[4], WAKE[5]), WAKE[3], 3.0, secs)
    at = WAKE[0]  # cumulative segment ends are the change times
    for dur, shape, size, lap, turn, drawn in SEGMENTS:
        if at >= secs - 1.3:
            break
        out = out.change(at, FADE, _seg_terms(shape, size, lap, turn, drawn), lap)
        at += dur
    return Program("ID", seed, secs, path=out)


def shell_wall_mm(k: float, radius_mm: float) -> float | None:
    """mm of wall of one homogeneous shell (nothing inside) whose k is `k` at this radius; None outside
    a solid's 0.40 and a thin shell's 2/3."""
    if not 0.40 < k < 2 / 3:
        return None
    lo, hi = 0.0, radius_mm * (1 - 1e-9)  # k falls as the wall thickens: shell_k(lo) > k > shell_k(hi)
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if shell_k(radius_mm, mid) > k:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def classify(k: float, se: float, radius_mm: float) -> str:
    """The card's words, only where the error allows them: the 2-sigma interval must lie inside one
    region (solid below 0.47, thick shell 0.47-0.60 with its wall inverted, thin shell above 0.60)."""
    if not (math.isfinite(k) and math.isfinite(se)):
        return ""
    lo, hi = k - 2 * se, k + 2 * se
    if hi <= 0.47:
        return "solid"
    if lo >= 0.60:
        return "thin shell"
    if lo > 0.47 and hi < 0.60 and (x := shell_wall_mm(k, radius_mm)) is not None:
        return f"thick shell of about {x:.1f} mm"
    return ""


def drawn_ball(seed: int) -> Ball:
    """A study ball: relief, drag and radius over hw/ballsample.py's ranges (sample_ball), k uniform
    in 0.35..0.70 and the centre offset uniform in 0..2 mm drawn over it."""
    rng = np.random.default_rng([seed, 9101])
    base = sample_ball(seed)
    return replace(
        base,
        name=f"bid:{seed}",
        k=float(rng.uniform(0.35, 0.70)),
        heavy=float(rng.uniform(0.0, 2e-3)),
    )


def _inputs(log, prog: Program):
    """(t_sight, xy, t_pose, pose, ref_accel) on the programme clock, from a scenarios.run log: only
    what the host knows (sighting exposures and places, the commanded pose, the path it was given)."""
    began = log["began"]
    ts = np.array([f.t - log["t0"] - began for f in log["frames"] if f.xy is not None])
    xy = np.array([f.xy for f in log["frames"] if f.xy is not None], float)

    path = prog.path
    assert path is not None  # a played programme carries its path (control/balltests.py Program)

    def ref(q):  # the commanded path's acceleration
        return path.at(np.asarray(q, float))[2]

    return ts, xy, log["t"] - began, log["cmd"], ref


def _sighted_radius(truth: Ball, seed: int) -> float:
    """The radius the sightings gave, ~0.5% either way of the truth (the study's draw, one per
    seed, the same for every estimator on the trial)."""
    rng = np.random.default_rng([seed, 9102])
    return truth.radius_mm * float(np.exp(rng.normal(0.0, 0.005)))


def run_one(seed: int, secs: float = 60.0) -> dict:
    """One study ball on its drawn machine (evals/machines.py): the row as JSON (truth, the fit at
    every duration, how far the ball came and how far the plate tilted)."""
    m = machines.measured("tennis", seed)
    truth = drawn_ball(seed)
    prog = programme(secs)
    _, log = play(
        {"kind": "test", "program": prog, "level": m.level},
        "tennis",
        camera=m.camera,
        seed=seed,
        perturb=m.build,
        truth=truth,
    )
    row: dict = {
        "seed": seed,
        "secs": secs,
        "truth": {
            "k": truth.k,
            "heavy_mm": truth.heavy * 1e3,
            "radius_mm": truth.radius_mm,
            "mass_g": truth.mass * 1e3,
        },
        "level_deg": m.level,
        "began": log["began"] is not None,
    }
    if log["began"] is None:
        row["error"] = "never started"
        return row
    played = (log["t"] >= log["began"]) & (log["t"] <= log["began"] + secs)
    row["r_max_mm"] = float(np.hypot(log["pos"][played, 0], log["pos"][played, 1]).max())
    row["tilt_max_deg"] = float(np.hypot(log["cmd"][played, 3], log["cmd"][played, 4]).max())
    row["tilt_rms_deg"] = float(np.sqrt(np.mean(np.hypot(log["cmd"][played, 3], log["cmd"][played, 4]) ** 2)))
    radius = row["radius_sighted_mm"] = _sighted_radius(truth, seed)
    ts, xy, t_pose, pose, ref = _inputs(log, prog)
    row["est"] = {}
    for dur in DURATIONS:
        if dur > secs:
            continue
        try:
            e = ballidfit.estimate(ts, xy, t_pose, np.asarray(pose, float), ref, radius, dur)
            row["est"][str(int(dur))] = {k: (v.tolist() if hasattr(v, "tolist") else v) for k, v in e.items()}
        except ValueError as ex:
            row["est"][str(int(dur))] = {"error": str(ex)}
    return row


def card(seed: int, secs: float = 60.0) -> str:
    """One simulated ball played and read: radius, k with its error and the words the error allows,
    the offset with its error, the drag."""
    row = run_one(seed, secs)
    if "error" in row:
        return f"seed {seed}: not identified ({row['error']})"
    radius = row["radius_sighted_mm"]  # the radius the sightings gave, not the simulator's truth
    e = row["est"][str(int(secs))]
    if "error" in e:
        return f"seed {seed}: radius {radius:.1f} mm, not identified ({e['error']})"
    words = classify(e["k"], e["k_se"], radius)
    said = f"k = {e['k']:.3f} ± {e['k_se']:.3f}" + (f", {words}" if words else ", no shell word the error allows")
    return (
        f"seed {seed}: radius {radius:.1f} mm; {said}; "
        f"centre offset {e['offset_mm']:.2f} ± {e['offset_se']:.2f} mm; "
        f"drag {e['drag_c']:.0f} mm/s² rolling + {e['drag_q']:.4f}/mm quadratic "
        f"(a homogeneous shell with nothing inside is assumed for the words)"
    )


def _seeds(text: str) -> range:
    first, _, last = text.partition("-")
    if not (first.isdecimal() and (last or first).isdecimal() and int(first) <= int(last or first)):
        raise argparse.ArgumentTypeError(f"{text!r}: want seeds as 0-4, or one")
    return range(int(first), int(last or first) + 1)


def _told(rows_got, dur, landmark, word):
    n = told = 0
    for r in rows_got:
        if abs(r["truth"]["k"] - landmark) < 0.03:
            n += 1
            e = r["est"][str(int(dur))]
            told += classify(e["k"], e["k_se"], r["radius_sighted_mm"]) == word
    return told, n


def summary(rows: list[dict]) -> str:
    """Bias, rms and error honesty per duration over study rows, and the farthest any ball came."""
    lines = []
    for dur in DURATIONS:
        key = str(int(dur))
        got = [r for r in rows if "k" in r.get("est", {}).get(key, {})]
        if not got:
            lines.append(f"{key} s: no ball read")
            continue
        est = [r["est"][key] for r in got]
        err = np.array([e["k"] - r["truth"]["k"] for e, r in zip(est, got, strict=True)])
        z = np.abs(err / np.array([e["k_se"] for e in est]))
        off = np.array([e["offset_mm"] - r["truth"]["heavy_mm"] for e, r in zip(est, got, strict=True)])
        solid, thin = _told(got, dur, 0.40, "solid"), _told(got, dur, 2 / 3, "thin shell")
        lines.append(
            f"{key} s: n={len(got)} of {len(rows)} bias {err.mean():+.3f} rms {np.sqrt((err**2).mean()):.3f} "
            f"|z|<1 {(z < 1).mean():.2f} |z|<2 {(z < 2).mean():.2f} offset rms {np.sqrt((off**2).mean()):.2f} mm "
            f"solid {solid[0]}/{solid[1]} thin {thin[0]}/{thin[1]}"
        )
    far = [r["r_max_mm"] for r in rows if "r_max_mm" in r]
    return "\n".join([*lines, f"farthest from the centre {max(far):.1f} mm" if far else "no ball played"])


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="evals.ballid", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--seeds", type=_seeds, default=range(3), help="card mode: simulated balls to play (0-2)")
    ap.add_argument("--secs", type=float, choices=DURATIONS, default=60.0, help="card mode: programme length, s")
    ap.add_argument("--study", type=_seeds, default=None, help="study mode: seed range, one JSON row each on stdout")
    ap.add_argument("--jobs", type=int, default=1, help="study mode: worker processes")
    a = ap.parse_args(argv)
    if a.study is None:
        for seed in a.seeds:
            print(card(seed, a.secs), flush=True)
        return
    rows = []
    with mp.Pool(a.jobs) as pool:
        for row in pool.imap_unordered(run_one, a.study):  # printed as they land: a cut-off run keeps its rows
            rows.append(row)
            print(json.dumps(row), flush=True)
    print(summary(rows), file=sys.stderr)


if __name__ == "__main__":
    main()
