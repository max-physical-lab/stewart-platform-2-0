"""The shadow offline: a raw log (host/link/linklog.py read_raw: every byte the link carried) fed through the
same Shadow the live feed runs (host/shadow/engine.py), in link time, in this process. Pure parts: chunks() (the records by link
time, the live feed's rhythm) and theta_track() (the G474's clock minus the host's, from the STATUS records by their arrival time:
the G474 ClockModel rule the live feed uses, host/clock/model.py). The loop: one Shadow, fed each chunk until it has caught up with the
newest record; every completed window is kept.

    uv run python -m host.shadow.replay RAWBASE [--bench] [--mode window|free] [--calibration FILE]

writes RAWBASE.shadow JSON: {windows: [...], rt, skipped, masked}; `--bench` prints the simulated-per-wall rate. Run it through
tools/run.sh (it simulates: the plant is heavy). The calibration's zero error (host/cal/calib.py) is the Shadow's cal."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

from core import durable
from host.link.linklog import read_raw
from host.shadow import events as ev
from core import paths
from core.rig import rig_of
from host.cal import calib
from host.clock.model import ClockModel
from host.link.fwcfg import const

CHUNK_S = 0.05  # s of link time per feed call (the live feed's rhythm: 20 Hz)
ZERO_RECENT = {"p99_ms": None, "max_ms": None, "overruns": 0}  # offline: no tick lateness to report
CATCH_UP_CALLS = 400  # feed calls per group at most (a bound: the budget per call is wall time, so a slow run needs many)


class _Call:
    """What Shadow.feed reads off its call: whether the caller cancelled it (never, offline)."""

    def cancelled(self) -> bool:
        return False


def chunks(records, dt: float = CHUNK_S) -> list[list]:
    """The time-ordered records grouped so that each group opens at a record and spans dt s of link time (records keep their order;
    an empty stretch of the log makes no group)."""
    out: list[list] = []
    cur: list = []
    edge = -np.inf
    for r in records:
        if r[0] >= edge:
            if cur:
                out.append(cur)
            cur = []
            edge = r[0] + dt
        cur.append(r)
    if cur:
        out.append(cur)
    return out


def theta_track(records) -> list[tuple[float, float]]:
    """(link time, theta) at each STATUS record: theta = the G474's clock minus the host's, by the G474's ClockModel fed the arrival time (the
    record's link time) and the status's own `now` and `off` (host/clock/model.py: the same rule as the live feed)."""

    cs, out = ClockModel(const("RISE"), const("PLAY_REBASE")), []
    for e in ev.Events().feed(records):
        if isinstance(e, ev.Status):
            cs.sample(e.t_rx, e.now, e.off)
            out.append((e.t_rx, cs.theta))
    return out


def _theta_at(track: list, i: int, t: float) -> tuple[int, float]:
    """Advance the track to the last status at or before t: (the new index, theta; 0.0 before the first status)."""
    theta = track[i - 1][1] if i else 0.0
    while i < len(track) and track[i][0] <= t:
        theta = track[i][1]
        i += 1
    return i, theta


def replay(records: list, rig: dict, cal=None, *, mode: str = "window") -> dict:
    """Feed the records through one Shadow; -> {windows, rt, skipped, masked}. rt: simulated seconds per wall second."""
    from host.shadow.engine import LEAD, Shadow  # lazy: defers coal/mujoco/numba/scipy

    sh = Shadow(rig, cal, {"mode": mode})
    track, i, theta = theta_track(records), 0, 0.0
    windows: list[dict] = []
    seen = None
    wall0 = time.perf_counter()
    simulated0 = sh.t
    for group in chunks(records):
        i, theta = _theta_at(track, i, group[-1][0])
        info = {"theta": theta, "paused": False, "cal": None if cal is None else np.asarray(cal, float), "gap": False, "recent": ZERO_RECENT, "tap_dropped": 0}
        sh.feed(_Call(), group, info)
        for _ in range(CATCH_UP_CALLS):  # caught up with the group before the next one (a call that moves nothing ends it)
            if sh.latest - sh.t <= LEAD + CHUNK_S:
                break
            before = sh.t
            sh.feed(_Call(), [], info)
            if sh.t == before:
                break
        if sh.win.last is not None and sh.win.last is not seen:
            seen = sh.win.last
            windows.append(seen)
    wall = time.perf_counter() - wall0
    return {"windows": windows, "rt": (sh.t - simulated0) / wall if wall > 0 else None, "skipped": len(sh.skipped), "masked": dict(sh.win.samples.masked)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m host.shadow.replay", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("base", help="the raw log's base (RAWBASE: the .raw.N segments)")
    ap.add_argument("--bench", action="store_true", help="print the simulated-per-wall rate")
    ap.add_argument("--mode", default="window", choices=("window", "free"))
    ap.add_argument("--calibration", default=None, help="the calibration file (its zero error is the shadow's cal; default: none)")
    a = ap.parse_args(argv)

    cal = None
    path = Path(a.calibration) if a.calibration else paths.calibration_path()
    if path.exists():
        cal = np.asarray(calib.load(str(path)).zero_error, float)
    res = replay(list(read_raw(a.base)), rig_of(), cal, mode=a.mode)
    out = Path(f"{a.base}.shadow.json")
    body = json.dumps({"windows": res["windows"], "rt": res["rt"], "skipped": res["skipped"], "masked": res["masked"]}, default=float)
    durable.replace_file(out, body.encode(), fullsync=False)  # a product: replay of the raw link log reproduces it
    print(f"{out}: {len(res['windows'])} window(s)" + (f", rt {res['rt']:.2f}" if a.bench and res["rt"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
