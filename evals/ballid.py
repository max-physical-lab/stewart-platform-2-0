"""What is this ball? Play with it for a minute and say: radius, k = I/(m r^2), centre-of-mass
offset, drag. The simulator study and the card, simulated or off a hub's own recording.

    uv run python -m evals.ballid [--seeds 0-2] [--secs 60]     cards for drawn balls (simulated)
    uv run python -m evals.ballid --study 0-49 [--jobs 4]
    uv run python -m evals.ballid --hub sim|real|URL [--record NAME]

The programme is control/ballid.py (`programme`, its wake and why it is shaped so): a hub plays it by
`mode balance --test ID` (control/balltests.py Program, CLAUDE.md rule 10 - no new motion verb, and no
level to pass), and this module imports the same one home for the study. The host believes in a tennis
ball throughout. `--hub` plays it once there the way the ball tests run on a hub
(evals/balltests.py `on_hub`: the ball placed on a simulated hub, the legs looked at before and after on
the real one), takes the run's recording from the hub, whichever Mac it runs on, and reads the card from
it (bench/ballrun.py, the one tape reader)
with only what a host knows: the sightings at their exposure times, the commanded poses, the path asked,
and the radius the camera read. A run whose ball left the plate, whose camera lost too much of it, or
whose leg is loose gives no card, and says why in one sentence.

The study below measures it in simulation on drawn balls it was not tuned on: seeds 600-699 (the
range the first study used) and 700-899 (new balls); the numbers are in control/ballid.py.

The estimator is evals/ballidfit.py (instrumental variables on the commanded reference; Ljung,
closed-loop identification). This module is the study harness and the card. The words
"solid / thick shell of about x mm / thin shell" assume one homogeneous shell with nothing inside
(hw/ball.py `shell_k` inverted); the card says so.
"""

from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

import numpy as np

from control.ballid import TEST, programme
from control.balltests import SEEN_MIN, Program
from evals import ballidfit, machines
from evals.scenarios import run as play
from hw.ball import Ball, shell_k
from hw.ballsample import sample_ball

DURATIONS = (10.0, 20.0, 30.0, 60.0)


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


def card_from_estimate(radius_mm: float, e: dict) -> str:
    """The card for one read ball, in plain words for the person at the machine: its size, its k with
    its error (and the solid/shell word the error allows), how far its heavy side is off centre with its
    error, or that none is told (within two of them), and its drag."""
    words = classify(e["k"], e["k_se"], radius_mm)
    said = (
        f"k = {e['k']:.3f} ± {e['k_se']:.3f} ({words})"
        if words
        else f"k = {e['k']:.3f} ± {e['k_se']:.3f} (too wide to call solid or shell)"
    )
    off, off_se = e["offset_mm"], e["offset_se"]
    side = f"{off:.2f} ± {off_se:.2f} mm off centre" if off > 2 * off_se else f"none told (under {2 * off_se:.2g} mm)"
    note = " (the shell word takes one hollow ball with nothing inside)" if words else ""
    return (
        f"radius {radius_mm:.1f} mm; {said}; "
        f"heavy side {side}; "
        f"drag {e['drag_c']:.0f} mm/s² rolling + {e['drag_q']:.4f}/mm quadratic{note}"
    )


def card(seed: int, secs: float = 60.0) -> str:
    """One simulated ball played and read (its card, `card_from_estimate`)."""
    row = run_one(seed, secs)
    if "error" in row:
        return f"seed {seed}: not identified ({row['error']})"
    radius = row["radius_sighted_mm"]  # the radius the sightings gave, not the simulator's truth
    e = row["est"][str(int(secs))]
    if "error" in e:
        return f"seed {seed}: radius {radius:.1f} mm, not identified ({e['error']})"
    return f"seed {seed}: {card_from_estimate(radius, e)}"


def _no_card(verdict: dict) -> str | None:
    """Why a hub run gives no card (None: it gives one), from its verdict (host/base/balljudge.py):
    the ball left the plate, or the camera had it for less than SEEN_MIN of the run, or the run is void
    for another reason the judge states. Whether the ball kept to the path is not asked: ID is no level."""
    if verdict.get("rail", {}).get("contacts"):
        return "No card: the ball left the plate."
    if (seen := verdict.get("seen_pct")) is not None and seen < 100 * SEEN_MIN:
        return f"No card: the camera lost the ball for too much of the run (it saw it {seen:g} % of the time)."
    if verdict.get("void"):
        return f"No card: {verdict['void']}."
    return None


def card_from_recording(name: str) -> str:
    """The card of one recorded ID run (`name`: its record name or tape file), read back by the one tape
    reader (bench/ballrun.py) with only what a host knows: the sightings at their exposure times, the
    commanded poses, the path the recording kept, and the radius the camera read (its `ball` meta)."""
    from bench import ballrun, inputs
    from host.tapes import tape as tapemod

    file, rig, cam = inputs.of(name)
    meta = tapemod.run_meta(tapemod.header_of(str(file)))
    kept, ball = meta.get("test"), meta.get("ball") or {}
    if kept is None:
        return "No card: the recording has no ball programme in it."
    if (why := _no_card(kept["verdict"])) is not None:
        return why
    radius = ball.get("radius_mm")
    if radius is None:
        return "No card: the camera never sized the ball."
    prog = Program.from_dict(kept["program"])
    path = prog.path
    assert path is not None  # (an ID run's recording keeps its path)
    read = ballrun.read_ball(name, cam, np.asarray(rig["platform"]["center"], float), float(radius))
    t0 = kept["t0"]

    def ref(q):
        return path.at(np.asarray(q, float))[2]

    try:
        e = ballidfit.estimate(
            read.t - t0, read.xy, read.run.tick_t - t0, read.run.setpoint, ref, float(radius), prog.secs
        )
    except ValueError:
        return "No card: the ball did not roll enough to tell what it is."
    return card_from_estimate(float(radius), e)


def card_from_hub(hub: str, name: str) -> str:
    """The card of the ID run `name` of `hub`, whichever Mac that runs on: its recording is fetched from it
    (`runs tape`) and holds the rig and the calibration the run had."""
    with tempfile.TemporaryDirectory(prefix="ballid.") as d:
        file = Path(d) / f"{name}.tape.mcap"
        words = ["--hub", hub, "runs", "tape", name, "--out", str(file)]
        subprocess.run([sys.executable, "-m", "host.client", *words], check=True, stdout=sys.stderr)
        return card_from_recording(str(file))


def hub_card(hub: str, record: str | None) -> str:
    """Play the programme once on `hub` (sim, real or a URL) through `host.client mode balance --test ID`
    (evals/balltests.py `on_hub`, the way the ball tests run there), and read its card. A loose leg on the real hub (looked at before and after) gives no card."""
    from evals.balltests import on_hub

    runs = on_hub(hub, hub != "real", record or time.strftime("ballid-%m%d-%H%M"), "")
    verdict = next(iter(runs(TEST, [0], 0)))
    if "stop" in verdict:  # (a leg loose, before or after the run: evals/legs.py via on_hub)
        return "No card: a leg is loose, so the run cannot be trusted."
    if (name := verdict.get("run")) is None:
        return "No card: the run was not made."
    return card_from_hub(hub, name)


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
        off_z = np.abs(off / np.array([e["offset_se"] for e in est]))
        solid, thin = _told(got, dur, 0.40, "solid"), _told(got, dur, 2 / 3, "thin shell")
        lines.append(
            f"{key} s: n={len(got)} of {len(rows)} bias {err.mean():+.3f} rms {np.sqrt((err**2).mean()):.3f} "
            f"|z|<1 {(z < 1).mean():.2f} |z|<2 {(z < 2).mean():.2f} offset rms {np.sqrt((off**2).mean()):.2f} mm "
            f"|z|<2 {(off_z < 2).mean():.2f} "
            f"solid {solid[0]}/{solid[1]} thin {thin[0]}/{thin[1]}"
        )
    far = [r["r_max_mm"] for r in rows if "r_max_mm" in r]
    return "\n".join([*lines, f"farthest from the centre {max(far):.1f} mm" if far else "no ball played"])


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="evals.ballid", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--seeds", type=_seeds, default=None, help="card mode: simulated balls to play (0-2)")
    ap.add_argument("--secs", type=float, choices=DURATIONS, default=60.0, help="card mode: programme length, s")
    ap.add_argument("--study", type=_seeds, default=None, help="study mode: seed range, one JSON row each on stdout")
    ap.add_argument("--jobs", type=int, default=1, help="study mode: worker processes")
    ap.add_argument(
        "--hub",
        default=None,
        help="play the programme once on this hub (sim, real or a URL) and print the card from its recording",
    )
    ap.add_argument("--record", default=None, help="--hub: the recording's name (default: ballid-<date>-<time>)")
    a = ap.parse_args(argv)
    if a.hub is not None:
        if a.study is not None or a.seeds is not None or a.secs != 60.0:
            ap.error("--hub plays the one programme: no --study, --seeds or --secs with it")
        print(hub_card(a.hub, a.record), flush=True)
        return
    if a.study is None:
        for seed in a.seeds or range(3):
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
