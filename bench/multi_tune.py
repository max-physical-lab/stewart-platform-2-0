"""Several drives at once on one bus through the board-timed stream (firmware stream.c: `a id,id,id period speed read_div`); the work is in group_run.py.

    uv run python -m bench.multi_tune <grid> OUT.json [--ids 4,5,6]      grid: first | rate | lead
Stop bench.jog first (exclusive port). Each drive plays the same sine; the board interleaves the F5s (period/n apart) and asks every drive for
0x31 right after its F5 (read_div). Rows: per-drive tracking error, read rate and gaps, board TEC/underruns, bus load estimate.
Raw replies of each run go to design/out/multi-tune/<tag>.npz (board time, counts per drive, targets)."""
from __future__ import annotations

import argparse
import glob
import json
from pathlib import Path

import numpy as np

from .jog import Rig
from . import group_run

RAW = Path(__file__).resolve().parent.parent / "design" / "out" / "multi-tune"
FAST = {"profile": "sine", "amplitude": 100.0, "omega": 6.0, "omega_end": 6.0, "duration": 6.0, "rise": 0.5, "fall": 0.5}


def grid(name: str):
    """(tag, kwargs) rows: hz = per-drive F5 rate, div = a read every div-th F5 of each drive, lead ms."""
    if name == "first":
        yield "first_400_1", {"hz": 400, "div": 1}
    elif name == "rate":
        for hz in (250, 333, 400, 500):
            for div in (1, 2):
                yield f"R_{hz}_{div}", {"hz": hz, "div": div}
    elif name == "lead":
        for lead in (1.0, 1.75, 2.5, 3.5, 4.5):
            yield f"L_{lead}", {"hz": 400, "div": 1, "lead": lead}
    elif name == "rel":  # TEC events are random: repeat each configuration (amp deg = motion size; 5 deg is nearly standing still)
        for rep in range(3):
            for hz, div, lead in ((400, 1, 2.5), (333, 1, 4.0), (250, 1, 4.0), (400, 2, 2.5)):
                yield f"E_{hz}_{div}_{rep}", {"hz": hz, "div": div, "lead": lead}
            yield f"E_still_{rep}", {"hz": 400, "div": 1, "lead": 2.5, "amp": 5.0}
    else:
        raise SystemExit(f"unknown grid {name}")


def run(rig: Rig, ids: list[int], tag: str, cfg: dict, hz=400.0, div=1, lead=3.5, stagger=0.0, ma=3000) -> dict:
    t = rig.lab.begin("manual")
    if t is None:
        raise SystemExit("device busy")
    try:
        group_run.prepare(rig, ids, ma, t)
        res = group_run.play(rig, ids, cfg, hz, div, lead, stagger, t.cancelled)
    finally:
        rig.lab.finish(t)
    row, save = group_run.summarize(rig, ids, res, cfg, hz, div, lead)
    row.update({"tag": tag, "stagger": stagger, "ma": ma, "bus_load_worst_case": round(group_run.bus_load(len(ids), hz, div), 3)})
    RAW.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(RAW / f"{tag}.npz", **save)
    print(json.dumps(row), flush=True)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("grid")
    ap.add_argument("out")
    ap.add_argument("--ids", default="4,5,6")
    a = ap.parse_args()
    ids = [int(x) for x in a.ids.split(",")]
    rig = Rig((sorted(glob.glob("/dev/cu.usbmodem*")) or [""])[0], 16.0)
    if rig.br.error:
        raise SystemExit(rig.br.error)
    try:
        rig.scan()
        if not set(ids) <= set(rig.servos):
            raise SystemExit(f"missing drives: {sorted(set(ids) - set(rig.servos))}")
        rows = []
        for tag, kw in grid(a.grid):
            amp = kw.pop("amp", FAST["amplitude"])
            rows.append(run(rig, ids, tag, {**FAST, "amplitude": amp}, **kw))
            json.dump(rows, open(a.out, "w"), indent=1)
    finally:
        rig.stop_all()  # every drive braked, also when a run raised


if __name__ == "__main__":
    main()
