"""The balancer scorecard.

    uv run python -m bench.card measure TAPE... --radius MM [--source real|sim] [--group LABEL] [--variant NAME] [--swap-mm MM] [--rig FILE] [--calib FILE] -o ROWS.jsonl
    uv run python -m bench.card report ROWS.jsonl... [--axes a,b,…] [--same A,B] [--group LABEL] [-o FILE]
    uv run python -m bench.card plan ROWS.jsonl... --axis NAME --delta D [--power 0.8] [--group LABEL]

`measure` reads each tape (a recorded run of either machine) into one record line; `report` pools the records of one or more files by ball, source
and variant and prints the card (bench/card/render.py: the table, the A/A check, the front, the verdict over every ball) and writes it as JSON. `plan` says how many
trials per arm tell a difference D on an axis (bench/card/plan.py). SIM trials come from `evals.balltests`, whose json keeps each run's raw record (a Trial). Axes and what they mean: bench/card/axes.py, bench/card/measure.py.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

from bench import inputs
from bench.card.card import aa_check, across, build, front
from bench.card.plan import plan, text
from bench.card.measure import measure
from bench.card.read import from_tape, mark_swaps
from bench.card.render import report
from bench.card.trial import Trial


def load(files: list[Path]) -> list[dict]:
    """The records of the files: a `.jsonl` of `measure`'s lines, or `evals.balltests`'s json (each run's raw `trial`, scored now; a void run is none, nor
    is one that follows a path: the scorecard is of points to rest at)."""
    out: list[dict] = []
    for f in files:
        if f.suffix == ".json":
            levels = [level for ladder in json.loads(f.read_text())["ladders"] for level in ladder["levels"]]
            runs = [v for level in levels for v in level["verdicts"] if v["void"] is None and v["trial"] is not None]
            out += [measure(Trial.from_dict(v["trial"])) for v in runs]
        else:
            out += [json.loads(line) for line in f.read_text().splitlines() if line.strip()]
    return out


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="bench.card", description=(__doc__ or "").splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure")
    m.add_argument("tape", nargs="+")
    m.add_argument(
        "--radius",
        type=float,
        required=True,
        help="the ball's radius, mm (as bench.ballrun's --ball: it places the ball on the plate)",
    )
    m.add_argument("--source", default="real", choices=["real", "sim"])
    m.add_argument(
        "--group",
        default="",
        help="the ball group of these tapes (a name for the ball: the tape does not keep the identified ball, #1000)",
    )
    m.add_argument("--variant", default="", help="default: the tape's own `ctl`")
    m.add_argument(
        "--swap-mm",
        type=float,
        default=3.0,
        help="a tape whose ball was read this much larger or smaller than the one before (tapes in the order run) begins on a new ball",
    )
    inputs.add_args(m)
    m.add_argument("-o", "--out", type=Path, required=True)
    r = sub.add_parser("report")
    r.add_argument("rows", nargs="+", type=Path)
    r.add_argument("--axes", default="", help="the Pareto axes (default: every front axis)")
    r.add_argument(
        "--same",
        action="append",
        default=[],
        metavar="A,B",
        help="two variants that are one config (an A/A pair; the same recorded ctl under two names is found alone)",
    )
    r.add_argument(
        "--group",
        default="",
        help="read every record as this ball group (pool balls the files name apart: the random balls of one bench)",
    )
    r.add_argument("-o", "--out", type=Path)
    pl = sub.add_parser(
        "plan", help="trials per arm that separate a difference, from the per-trial spread the files show"
    )
    pl.add_argument("rows", nargs="+", type=Path)
    pl.add_argument("--axis", required=True)
    pl.add_argument("--delta", type=float, required=True, help="the difference to tell, in the axis's unit")
    pl.add_argument("--power", type=float, default=0.8)
    pl.add_argument("--group", default="")
    return ap


def run_measure(a: argparse.Namespace) -> None:
    """`measure`: the tapes, in the order given (the order run), as one record line each, each read with its run's rig and camera (its record's)."""
    extra = {k: v for k, v in {"group": a.group, "variant": a.variant, "source": a.source}.items() if v}
    trials = []
    for name in a.tape:
        file, rig, cam = inputs.of(name, a.rig, a.calib)
        center, edge = np.asarray(rig["platform"]["center"], float), float(rig["platform"]["radius"])
        trials.append(from_tape(str(file), cam, center, a.radius, extra, edge_mm=edge))
    a.out.write_text("\n".join(json.dumps(measure(tr)) for tr in mark_swaps(trials, a.swap_mm)) + "\n")


def run_report(a: argparse.Namespace, card: dict[str, Any]) -> None:
    """`report`: the card as text and, with -o, as JSON ({card, checks: A/A and front per ball and source, across: the verdict over every ball})."""
    same = [(x, y) for x, _, y in (p.partition(",") for p in a.same)]
    names = [x for x in a.axes.split(",") if x] or None
    print(report(card, names, same))
    if a.out:
        checks = {
            g: {s: {"aa": aa_check(c, same), "front": front(c, names)} for s, c in by.items()} for g, by in card.items()
        }
        across_all = {s: across(card, s, names) for s in {s for by in card.values() for s in by}}
        a.out.write_text(json.dumps({"card": card, "checks": checks, "across": across_all}, indent=1) + "\n")


def main(argv: list[str] | None = None) -> None:
    a = parser().parse_args(argv)
    if a.cmd == "measure":
        return run_measure(a)
    rows = load(a.rows)
    if a.group:
        rows = [{**r, "meta": {**r["meta"], "group": a.group}} for r in rows]
    card = build(rows)
    if a.cmd == "plan":
        print(text(plan(card, a.axis, a.delta, a.power), a.axis, a.delta, a.power))
    else:
        run_report(a, card)


if __name__ == "__main__":
    main()
