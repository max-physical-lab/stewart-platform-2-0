"""The F5 delivery chatter, measured on the machine model (host/rules/plan.py's
chatter budget reads it): `uv run python -m host.session.delivery` -> delivery JSON (generated in web/assets/).

With F5 acc = 0 every frame steps a drive's reference, and the cascade
answers its distance from where the shaft follows: α_cmd = KV·(KP·(r − θ) − θ̇).
Frames applied evenly, one a host tick, make a band of ω/rate: the even-step
ripple KV·KP·ω/(2·rate). On the machine the
frames go through USB (hwc/motor/usb.py), the G474's delivery (the C firmware,
firmware/g474/core fw_send.c / fw_slots.c, run by host/emu/cmachine.py:
locked to each drive's tick, the reference holds one tick or, at the
pattern's gap, two), the CAN buses (hwc/motor/emu/world.py) and each drive's own
tick (reads take ticks
too, hwc/motor/emu/drive.py). No closed form holds every term (a hand composition
both double-counted and missed some), so it is measured: the live machine
(clocked drives, the G474's C firmware, USB) runs a 1 Hz yaw sweep (~330 RPM peak) for
SECONDS at each of PHASES G474 timer phases over a host period (the
crystal's ±50 ppm sweeps them all in ~25 s), for each of SEEDS draws of the
drives' clocks (their ticks' phases and rates); the ripple is α_cmd less its
WINDOW mean (the trajectory's own content is ≤ 5 Hz; a 5 ms mean hid the
50–200 Hz the timing beats into) per motor rad/s, where the motors run above
half their peak. Stored: the worst phase's peak as `spread` s, the band
beyond the even step it amounts to (coefficient = KV·KP·(1/rate + spread)/2),
so a servo refit rescales it. USB's rare hiccups (LATE, a late PC tick, a
lost frame: ASSUMED 1e-3 a frame) and the drives' rare late replies (0.2-1 ms
past their tick, 1.5 % of replies: hwc/motor/emu/drive.py REPLY_LATE, the share the
bench's) are left out: they pile frames up or move one F5 a tick, and the
drives saturate for a tick or two (measured 11-30: with them the worst peak
is 1.3-2x; before FW_LOST_N one late reply restarted the G474's tick fit and
the F5s slipped for a while: 2.9x). A run whose drives reach their ceiling
is refused (a clipped α would read low). Every timing term is ASSUMED or
from one bench drive; real frame arrivals are unmeasured (servo42d-model
K1/K7). `host/machine/timing.py`'s `timing()` holds every term the measurement reads — the model's
constants, the servo fit, the firmware's sources (firmware/g474/core) and the
files the plant is built from (stewart XML, rig JSON, servo JSON,
twin/materials.json: their hashes) — a change to any
makes the stored one stale; the code that measured it is recorded in
provenance JSON (generated in web/assets/) (source/provenance.py).

One signature of `timing()` is measured once per machine and copied by every other checkout (source/kept.py); `-o` elsewhere always
measures."""

from __future__ import annotations

import argparse
import json
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from core import procpool
from hwc.ops import durable
from plant.plant import Plant
from hwc.motor.emu.drive import REPLY_LATE
from hwc.motor.emu.servo import load
from source.terms import MACRO_DEFAULT
from source import kept, provenance
from space.cores import workers

from host.emu.cmachine import CMachine
from host.session.host import Host
from hwc.serve.machine.modes import Follow
from hwc.motor import usb
from hwc.motor.emu.clocks import machine_clocks
from host.session.runner import Runner
from host.machine.machine import FW_TICK
from host.machine.timing import FILES, OUT, PHASES, RATE_INT, REST_HOLD_S, SECONDS, SEEDS, SKIP, WINDOW, timing

STEADY = (REPLY_LATE[0], 0.0)  # the drives' reply timing without its rare late tails (left out: above)


@contextmanager
def quiet_usb():
    """USB without its rare hiccups (LATE, a late PC tick, DROP)."""
    saved = usb.LATE, usb.TICK_LATE, usb.DROP
    usb.LATE, usb.TICK_LATE, usb.DROP = (0.0, *saved[0][1:]), (0.0, *saved[1][1:]), 0.0
    try:
        yield
    finally:
        usb.LATE, usb.TICK_LATE, usb.DROP = saved


class _Stepwise(Plant):
    batches = False  # pyright: ignore[reportAssignmentType]  # the property as a constant; the runner hands it one step a call


def ripple(phase: float | None, seed: int = 1) -> np.ndarray:
    """|α_cmd − its WINDOW mean| per motor rad/s where the motors run above half
    their peak: the live machine (host/emu/cmachine.py: clocked drives, the G474's
    C firmware, USB) with its G474 timer at `phase` (of a tick; None: as drawn).
    (No lumped variant: the firmware places each F5 on its drive's tick, which
    an unclocked drive has none of.)"""
    rng = np.random.default_rng(seed)
    clocks, tim = machine_clocks(rng, 6)
    if phase is not None:
        tim = (tim[0], phase * FW_TICK)
    # the live plant, each step recorded; the plate rigid on its legs: how it sways is no part of when the frames arrive
    p = _Stepwise(None, clocks=clocks, macro=MACRO_DEFAULT, give=None)
    m = CMachine(plant=p, seed=seed, tim=tim, usb=True, jitter=STEADY).boot()
    host = Host(p.rig, RATE_INT)
    m.calibrate_host(host)
    run = Runner(host, m)
    run.advance(p.t + REST_HOLD_S)
    t0 = p.t  # (the boot's and the rest's are not the sweep's: Follow's time is from its first tick)
    host.mode = Follow(lambda t: [0, 0, 0, 0, 0, 10 * (1 - np.cos(2 * np.pi * t))])
    alphas, shafts, step = [], [], p.step

    def recorded():
        step()
        alphas.append(list(p.alpha))
        shafts.append(p.drive["ratio"] * p.cranks()[1])  # the shafts now (in a macro: its prediction)

    p.step = recorded
    p.take_load()  # (the boot's are not the sweep's)
    run.advance(t0 + SECONDS)
    if p.take_load().max() >= 0.999:
        raise RuntimeError(f"delivery: the drives reached their ceiling (phase {phase}, seed {seed}): α reads clipped")
    k = int(SKIP / p.servo_p["dt"])
    a, w = np.array(alphas)[k:], np.abs(np.array(shafts))[k:]
    kernel = np.ones(WINDOW) / WINDOW
    mean = np.array([np.convolve(c, kernel, mode="same") for c in a.T]).T
    rip, w = np.abs(a - mean)[WINDOW:-WINDOW], w[WINDOW:-WINDOW]
    fast = w > 0.5 * w.max()
    return rip[fast] / w[fast]


def run_one(task: tuple) -> dict:
    seed, k = task
    with quiet_usb():
        r = ripple(k / PHASES, seed)
    return {"seed": seed, "phase": k / PHASES, "max": float(r.max()), "p999": float(np.quantile(r, 0.999))}


def measure(n: int = 1) -> dict:
    """Over SEEDS × PHASES."""
    p, _ = load()
    kvkp = p["kv"] * p["kp"]
    with procpool.pool(n) as ex:
        per = list(ex.map(run_one, [(s, k) for s in SEEDS for k in range(PHASES)]))
    peak = max(x["max"] for x in per)
    return {
        "spread": 2 * peak / kvkp - 1 / RATE_INT,
        "peak": peak,
        "kvkp": kvkp,
        "even": kvkp / (2 * RATE_INT),
        "runs": per,
        "timing": timing(),
        "source": "host/session/delivery.py",
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("-j", "--workers", type=int, default=None, help="default: space/cores.py")
    ap.add_argument("-o", "--out", type=Path, default=OUT)
    a = ap.parse_args()
    if a.workers is not None and a.workers < 1:
        ap.error("--workers: at least 1")
    n = a.workers or workers()

    def build() -> None:
        durable.replace_file(
            a.out, json.dumps(measure(n), indent=1).encode(), fullsync=False
        )  # a product: `npm run delivery` regenerates it

    if a.out != OUT:
        build()
    else:
        kept.make("delivery.json", [OUT], timing, build)
    js = json.loads(a.out.read_bytes())
    if a.out == OUT:  # the asset: who measured it
        provenance.record(
            "delivery.json",
            "host.session.delivery",
            "npm run delivery",
            ["host/session/delivery.py"],
            FILES,
            js["timing"],
        )
    print(json.dumps(js, indent=1))


if __name__ == "__main__":
    main()
