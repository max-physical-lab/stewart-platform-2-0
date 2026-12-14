"""The balancer scorecard.

    uv run python -m bench.card measure TAPE... --radius MM [--source real|sim] [--group LABEL] [--variant NAME] [--swap-mm MM] -o ROWS.jsonl
    uv run python -m bench.card report ROWS.jsonl... [--axes a,b,…] [--group LABEL] [-o FILE]

`measure` reads each tape (a recorded run of either machine) into one record line; `report` pools the records of one or more files by ball, source
and variant and prints the card (bench/card/render.py) and writes it as JSON. SIM trials come from `evals.randomballs`, whose json keeps each trial's raw record (a Trial). Axes and what they mean: bench/card/axes.py, bench/card/measure.py.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from bench.card.card import build
from bench.card.measure import measure
from bench.card.read import from_tape, mark_swaps
from bench.card.render import report
from bench.card.trial import Trial
from core import paths
from core.rig import rig_of
from host.rules.applied import Applied
from hw.camera import Camera


def load(files: list[Path]) -> list[dict]:
    """The records of the files: a `.jsonl` of `measure`'s lines, or `evals.randomballs`'s json (each trial's raw `trial`, scored now)."""
    out: list[dict] = []
    for f in files:
        if f.suffix == ".json":
            out += [measure(Trial.from_dict(t["trial"])) for t in json.loads(f.read_text())["trials"]]
        else:
            out += [json.loads(line) for line in f.read_text().splitlines() if line.strip()]
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="bench.card", description=(__doc__ or "").splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure")
    m.add_argument("tape", nargs="+")
    m.add_argument("--radius", type=float, required=True, help="the ball's radius, mm (as bench.ballrun's --ball: it places the ball on the plate)")
    m.add_argument("--source", default="real", choices=["real", "sim"])
    m.add_argument("--group", default="", help="the ball group of these tapes (a name for the ball: the tape does not keep the identified ball, #1000)")
    m.add_argument("--variant", default="", help="default: the tape's own `ctl`")
    m.add_argument(
        "--swap-mm",
        type=float,
        default=3.0,
        help="a tape whose ball was read this much larger or smaller than the one before (tapes in the order run) begins on a new ball",
    )
    m.add_argument("--calib", type=Path, default=paths.calibration_path())
    m.add_argument("-o", "--out", type=Path, required=True)
    r = sub.add_parser("report")
    r.add_argument("rows", nargs="+", type=Path)
    r.add_argument("--axes", default="", help="the Pareto axes (default: every front axis)")
    r.add_argument("--group", default="", help="read every record as this ball group (pool balls the files name apart: the random balls of one bench)")
    r.add_argument("-o", "--out", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "measure":
        rig = rig_of()
        cam = Applied.load(a.calib).camera(Camera(rig))
        center = np.asarray(rig["platform"]["center"], float)
        extra = {k: v for k, v in {"group": a.group, "variant": a.variant, "source": a.source}.items() if v}
        trials = [from_tape(name, cam, center, a.radius, extra, edge_mm=float(rig["platform"]["radius"])) for name in a.tape]
        lines = [json.dumps(measure(tr)) for tr in mark_swaps(trials, a.swap_mm)]
        a.out.write_text("\n".join(lines) + "\n")
        return
    rows = load(a.rows)
    if a.group:
        rows = [{**r, "meta": {**r["meta"], "group": a.group}} for r in rows]
    card = build(rows)
    print(report(card, [x for x in a.axes.split(",") if x] or None))
    if a.out:
        a.out.write_text(json.dumps(card, indent=1) + "\n")


if __name__ == "__main__":
    main()
