"""A recorded tape as a scorecard `Trial`: bench/ballrun.py's one reader (`read_ball`) of a tape's ball, and the tape's own tick-rate setpoint."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import numpy as np

from bench import ballrun
from bench.card.trial import Trial, of
from host.tapes import tape
from hw.camera import Camera


OLD_CAP_DEG = (
    12.0  # the tilt cap of a tape whose header does not say its law's cone (before 2026-12-14: ControlSpec.tilt_max)
)


def from_tape(
    name: str,
    cam: Camera,
    center: np.ndarray,
    radius_mm: float,
    meta: dict[str, Any] | None = None,
    edge_mm: float = 140.0,
) -> Trial:
    """The tape `name` (a file or a record name of this state dir) as a trial. `radius_mm`: the ball's true radius, which the ball's place on the
    plate is projected with (as bench.ballrun does). The variant is the tape's own `ctl` (what the trial set: `mode balance --ctl`), unless `meta` has one."""
    read = ballrun.read_ball(name, cam, center, radius_mm)
    header = tape.run_meta(read.document.header)
    run = read.run
    end = float(run.tick_t[-1]) if read.end is None else read.end  # (the ball then taken home is no step of the trial)
    ran, ticks = read.t <= end, np.asarray(run.tick_t, float) <= end
    seen = np.isfinite(read.xy[ran, 0])
    ball = (header.get("ball") or {}).get("radius_mm")
    cap_deg = float((header.get("law") or {}).get("cone_deg", OLD_CAP_DEG))
    info = {
        "tape": read.file.name,
        "variant": str(header.get("ctl") or "default"),
        "source": "real",
        **({} if ball is None else {"read_radius_mm": ball}),
        **(meta or {}),
    }
    return of(
        read.t[ran],
        read.xy[ran],
        np.asarray(run.tick_t, float)[ticks],
        np.asarray(run.setpoint, float)[ticks, 3:5],
        read.marks,
        end,
        cap_deg=cap_deg,
        edge_mm=edge_mm,
        seen_pct=float(100 * seen.mean()) if len(seen) else 0.0,
        meta=info,
    )


def mark_swaps(trials: list[Trial], swap_mm: float = 3.0) -> list[Trial]:
    """The trials, in the order they were run, with `meta.swap` set on each whose ball (the radius the controller read it with, `read_radius_mm`) differs by
    more than `swap_mm` from the one before it: the first trial after a change of ball. One that already says `swap` keeps it; the first of the list, or
    one with no radius read, is not known to follow a change and is left unmarked."""
    out: list[Trial] = []
    before: float | None = None
    for tr in trials:
        r = tr.meta.get("read_radius_mm")
        changed = "swap" not in tr.meta and before is not None and r is not None and abs(r - before) > swap_mm
        out.append(replace(tr, meta={**tr.meta, "swap": True}) if changed else tr)
        before = before if r is None else r
    return out
