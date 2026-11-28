"""One-motor tuning harness: a grid of short runs through the real Rig/Oscillation path, one JSON row per run.

    uv run python -m bench.tune <grid> OUT.json [--id 4]      grid: read_rate | read_rate_clean | lead_ff | lead_fine | slow
Stop bench.jog first (the serial port is exclusive). No load, operator-attended. Rows: command/read rate, lead, ff, tracking error
(rms/max, rms after the best time shift), fitted delay, speed ripple, wire sigma, TEC peak, run id (raw data under design/out/bench-lab/).
Results of the 2026-11-14 pass: docs/hardware/servo42d-tuning-20261114/."""
from __future__ import annotations

import argparse
import glob
import json
import time

from . import suite_report as R
from .jog import Rig

FAST, SLOW, HARD = ("sine", 100, 6, 6, 6), ("sine", 5, 3, 3, 6), ("sine", 150, 5, 5, 6)  # profile, amp deg out, w0, w1, duration s


def grid(name: str):
    """(tag, profile-tuple, kwargs) rows."""
    if name == "read_rate":  # needs the IMU-skip firmware, otherwise a 2 s periodic glitch pollutes err_max
        for rd in (100, 200, 250, 300, 400, 500, 600):
            for nm, p in (("fast", FAST), ("slow", SLOW)):
                yield f"A_rd{rd}_{nm}", p, {"rd": rd}
        for hz in (250, 333, 500, 700):
            yield f"A_hz{hz}_fast", FAST, {"hz": hz, "rd": 250}
    elif name == "read_rate_clean":
        for rd in (250, 400, 500):
            for i in range(2):
                yield f"A2_rd{rd}_{i}", ("sine", 100, 6, 6, 8), {"rd": rd}
    elif name == "lead_ff":
        for nm, p in (("fast", FAST), ("hard", HARD)):
            for lead in (2.5, 3.5, 4.5):
                for ff in (0, 20, 40, 70, 100):
                    yield f"B_{nm}_L{lead}_F{ff}", p, {"lead": lead, "ff": ff}
    elif name == "lead_fine":  # after the hardware RX stamps
        for lead in (3.0, 3.25, 3.5, 3.75, 4.0):
            for rep in range(2):
                yield f"L_{lead}_{rep}", FAST, {"lead": lead, "rd": 500}
    elif name == "slow":  # lead / drive current / dead-band dither on slow, small moves; dither Hz must not be 250 (500 Hz F5: sin(pi k) = 0)
        S1, S2, S3 = ("sine", 5, 3, 3, 6), ("sine", 1, 2, 2, 6), ("sine", 20, 1, 1, 8)
        for nm, p in (("S1", S1), ("S2", S2), ("S3", S3)):
            for lead in (3.5, 5, 7, 9):
                yield f"C_{nm}_lead{lead}", p, {"lead": lead, "rd": 500}
        for nm, p in (("S1", S1), ("S2", S2)):
            for ma in (800, 1500, 2200, 3000):
                yield f"C_{nm}_ma{ma}", p, {"ma": ma, "rd": 500}
            for d in (0.05, 0.1, 0.2):
                for hz in (100, 125, 167):
                    yield f"D_{nm}_d{d}_{hz}", p, {"dith": d, "dhz": hz, "rd": 500}
    else:
        raise SystemExit(f"unknown grid {name}")


def one(rig: Rig, cid: int, tag: str, spec: tuple, hz=500.0, rd=400.0, lead=3.5, ff=0.0, dith=0.0, dhz=0.0, ma=3000) -> dict | None:
    prof, amp, w0, w1, dur = spec
    for _ in range(6):  # re-enable until the drive stands still
        t = rig.lab.begin("manual")
        if t is None:
            raise SystemExit("device busy")
        try:
            rig._act(cid, "enable", None, t)
        finally:
            rig.lab.finish(t)
        time.sleep(0.4)
        v = rig.servos[cid].rpm()
        if v is not None and abs(v) <= 1:
            break
    t = rig.lab.begin("manual")
    if t is None:
        raise SystemExit("device busy")
    try:
        rig._act(cid, "current", ma, t)  # not saved: back to the flash value at the next power-up
    finally:
        rig.lab.finish(t)
    rig.set_command_hz(hz)
    rig.read_hz, rig.lead_s, rig.ff_s2 = rd, lead / 1e3, ff / 1e6
    rig.dither_deg, rig.dither_hz = dith, dhz
    msg = rig.osc.start(cid, amp, w0, dur, profile=prof, omega_end=w1, rise=0.5, fall=0.5)
    if "started" not in msg:
        print(tag, "not started:", msg, flush=True)
        return None
    while rig.osc.active:
        time.sleep(0.2)
    snap = rig.osc.snapshot()
    time.sleep(1.2)
    run = R.load(snap["run_id"])
    a = R.analyze(run)
    row = {"tag": tag, "prof": prof, "amp": amp, "w": w0, "w1": w1, "hz": hz, "rd": rd, "lead": lead, "ff": ff, "dith": dith, "dhz": dhz, "ma": ma, "status": snap["status"], "run": snap["run_id"]}
    if a.get("ok"):
        w = (run["stats"].get("wire") or {}).get("b1", {})
        row |= {"err_rms": a["err_rms"], "err_max": a["err_max"], "fit": a["err_rms_fit"], "delay": a["delay_ms"], "ripple": a["ripple_rms_rpm"], "pk": a["peak_rpm_ref"],
                "wire_std": w.get("std_us"), "tec": run["stats"].get("tec_max"), "fb": snap.get("feedback_hz"), "n": a["n_samples"]}
    print(json.dumps(row), flush=True)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("grid")
    ap.add_argument("out")
    ap.add_argument("--id", type=int, default=4)
    a = ap.parse_args()
    rig = Rig((sorted(glob.glob("/dev/cu.usbmodem*")) or [""])[0], 16.0)
    if rig.br.error:
        raise SystemExit(rig.br.error)
    try:
        rig.scan()
        rows = []
        for tag, spec, kw in grid(a.grid):
            if (r := one(rig, a.id, tag, spec, **kw)) is not None:
                rows.append(r)
                json.dump(rows, open(a.out, "w"), indent=1)
    finally:
        rig.stop_all()  # every drive braked, also when a run raised


if __name__ == "__main__":
    main()
