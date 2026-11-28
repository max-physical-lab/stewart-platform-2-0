"""Single-motor stress suite: runs a matrix of profiles on the board-timed stream, then analyzes and plots every run.

    uv run python -m bench.suite [--port /dev/cu.usbmodemXXX] [--only name,name] [--id 3] [--tag label]

No-load, operator-attended. Output: design/out/bench-lab/suite-<stamp>-<tag>/ (summary.json, summary.md, one PNG per run, summary PNGs)."""
from __future__ import annotations

import argparse
import glob
import json
import time

from .jog import Rig
from .suite_report import ROOT, analyze, load, plot_run, summary_plots

# name: (profile, amplitude deg out, omega, omega_end, duration s, rise s, fall s)
MATRIX = {
    "slow_2deg": ("sine", 5, 0.5, 0.5, 10, 1, 1), "slow_10deg": ("sine", 20, 0.5, 0.5, 10, 1, 1), "slow_30deg": ("sine", 20, 1.5, 1.5, 10, 1, 1),
    "mid_100deg": ("sine", 50, 2, 2, 10, 1, 1), "mid_300deg": ("sine", 100, 3, 3, 10, 1, 1),
    "fast_600deg": ("sine", 100, 6, 6, 10, 1, 1), "fast_1000deg": ("sine", 100, 10, 10, 10, 1, 1), "accel_25k": ("sine", 40, 25, 25, 10, 1, 1),
    "sweep_0p5_20": ("sweep", 30, 0.5, 20, 20, 1, 1), "step_fast": ("step", 90, 1, 1, 3, 0.15, 0.15), "step_soft": ("step", 90, 1, 1, 3, 0.4, 0.4),
}


def run_one(rig: Rig, cid: int, name: str, spec: tuple, hz: float, lead_ms: float) -> str | None:
    profile, amp, w0, w1, dur, rise, fall = spec
    msg = ""
    for _ in range(6):  # after a hard run the drive can keep creeping for a second or two: re-enable until it stands still
        ticket = rig.lab.begin("manual")
        if ticket is None:
            print(f"[{name}] device busy")
            return None
        try:
            msg = rig._act(cid, "enable", None, ticket)
        finally:
            rig.lab.finish(ticket)
        time.sleep(0.4)
        v = rig.servos[cid].rpm()
        if v is not None and abs(v) <= 1:
            break
    rig.set_command_hz(hz)
    rig.lead_s = lead_ms / 1e3
    started = rig.osc.start(cid, amp, w0, dur, profile=profile, omega_end=w1, rise=rise, fall=fall)
    if "started" not in started:
        print(f"[{name}] not started: {started} ({msg})")
        return None
    while rig.osc.active:
        time.sleep(0.2)
    snap = rig.osc.snapshot()
    print(f"[{name}] {hz:g} Hz lead {lead_ms:g} ms -> {snap['status']}  run {snap['run_id']}")
    time.sleep(1.5)  # let the brake settle before the next enable/sync
    return snap["run_id"]


def plan(only: set[str] | None) -> list[tuple[str, tuple, float, float]]:
    runs = [(n, s, 500.0, 0.0) for n, s in MATRIX.items()]
    runs += [(f"lead{ms:g}_{b}", MATRIX[b], 500.0, ms) for b in ("mid_300deg", "fast_1000deg") for ms in (3.0, 4.5, 6.0)]
    runs += [(f"hz{hz:g}_mid_300deg", MATRIX["mid_300deg"], hz, 0.0) for hz in (250.0, 800.0)]
    return [r for r in runs if only is None or r[0] in only]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default=None)
    ap.add_argument("--id", type=int, default=3)
    ap.add_argument("--only", default=None)
    ap.add_argument("--tag", default="")
    ap.add_argument("--read-hz", type=float, default=400.0, help="board-polled 0x31 rate")
    a = ap.parse_args()
    port = a.port or (sorted(glob.glob("/dev/cu.usbmodem*")) or [""])[0]
    rig = Rig(port, 16.0)
    rig.read_hz = a.read_hz
    if rig.br.error:
        raise SystemExit(rig.br.error)
    try:
        rig.scan()
        out = ROOT / f"suite-{time.strftime('%Y%m%d-%H%M%S')}{'-' + a.tag if a.tag else ''}"
        out.mkdir(parents=True)
        results = []
        for name, spec, hz, lead in plan(set(a.only.split(",")) if a.only else None):
            rid = run_one(rig, a.id, name, spec, hz, lead)
            if rid is None:
                continue
            res = analyze(load(rid))
            res["name"] = name
            if res.get("ok"):
                plot_run(res, out / f"{name}.png")
            results.append({k: v for k, v in res.items() if not hasattr(v, "shape") and k not in ("t",)})
            (out / "summary.json").write_text(json.dumps(results, indent=1, default=float))
    finally:
        rig.stop_all()  # every drive braked, also when a run raised
    summary_plots(results, out)
    print("suite output:", out)


if __name__ == "__main__":
    main()
