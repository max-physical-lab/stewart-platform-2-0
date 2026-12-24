"""The shadow offline: a raw log (host/base/eventlog.py read_raw: every byte the link carried) fed through the Shadow
(host/shadow/engine.py), in link time, in this process. Pure parts: chunks() (the records by link time, 20 Hz) and theta_track()
(the G474's clock minus the host's, from the STATUS records by their arrival time: the G474 ClockModel rule, host/clock/model.py). The loop: one Shadow, fed each chunk until it has caught up with the
newest record; every completed window is kept.

    uv run python -m host.shadow.replay LOG [--bench] [--mode window|free] [--calibration FILE] [--rig FILE]

LOG: a link log's catalog id (bench/catalog.py `rel`, `links/link-….jsonl`; its segments are read on either disk), its path, or a raw
base. The log is read with what it ran on (#1006, #1048): the calibration revs its `calibration` events name (from the calibration history:
the first one's zero error is the Shadow's cal, each later one is switched to at its time, #1063) and the rig its `session` event names by
sha (the served one, when it is that); a log that does not name one, or names one this machine lacks, is refused unless the file is given.
Writes the result beside the raw base, as JSON named after it (in the state dir for an id): {windows, skipped, masked, card, inputs}, the
same every time (#1066), and prints the card (host/shadow/metrics.py `card`). `--bench` adds the
simulated-per-wall rate. Run it through jobdesk (it simulates: the plant is heavy)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from array import array
from collections.abc import Iterable, Iterator
from pathlib import Path

import numpy as np

from core import durable, paths, storage
from host.cal import calhist, calib
from host.clock.model import ClockModel
from host.link.calmodel import validate
from host.base.fwcfg import const
from host.base.eventlog import raw_time, read_raw, segments
from host.shadow import events as ev
from host.shadow.metrics import card, card_text
from host.tapes import pins

LOG_HEAD = 40  # lines: the session event and the opening calibration come before the first health lines (as bench/catalog.py reads them)
CHUNK_S = 0.05  # s of link time per feed call (20 Hz)


def chunks(records: Iterable, dt: float = CHUNK_S) -> Iterator[list]:
    """The time-ordered records grouped so that each group opens at a record and spans dt s of link time (records keep their order;
    an empty stretch of the log makes no group). Lazy: a whole log is never in memory (#1048: a 7-segment log is ~220 MB of records)."""
    cur: list = []
    edge = -np.inf
    for r in records:
        if r[0] >= edge:
            if cur:
                yield cur
            cur = []
            edge = r[0] + dt
        cur.append(r)
    if cur:
        yield cur


def theta_track(records: Iterable) -> np.ndarray:
    """(link time, theta) at each STATUS record, N x 2: theta = the G474's clock minus the host's, by the G474's ClockModel fed the arrival
    time (the record's link time) and the status's own `now` and `off` (host/clock/model.py: the same rule as the live feed)."""

    cs, t, theta = ClockModel(const("RISE"), const("PLAY_REBASE")), array("d"), array("d")
    for e in ev.Events().iter_events(records):
        if isinstance(e, ev.Status):
            cs.sample(e.t_rx, e.now, e.off)
            t.append(e.t_rx)
            theta.append(cs.theta)
    return np.column_stack((np.frombuffer(t), np.frombuffer(theta))) if t else np.empty((0, 2))


def _theta_at(track, i: int, t: float) -> tuple[int, float]:
    """Advance the track to the last status at or before t: (the new index, theta; 0.0 before the first status)."""
    theta = float(track[i - 1][1]) if i else 0.0
    while i < len(track) and track[i][0] <= t:
        theta = float(track[i][1])
        i += 1
    return i, theta


def replay(
    records: Iterable,
    rig: dict,
    cal=None,
    *,
    switches: Iterable = (),
    mode: str = "window",
    track: np.ndarray | None = None,
) -> dict:
    """Feed the records through one Shadow; -> {windows, rt, skipped, masked}. rt: simulated seconds per wall second. `track`: theta_track of
    the same records, if already available. Otherwise the engine samples the clock while decoding the records in one pass.
    `switches`: (link time, zero error) of the calibrations the host took later, in time order."""
    from host.shadow.engine import Shadow  # lazy: defers coal/mujoco/numba/scipy

    sh = Shadow(rig, cal, {"mode": mode})
    for t, later in switches:
        sh.switch_cal(t, later)
    clock = ClockModel(const("RISE"), const("PLAY_REBASE"))
    i = 0
    windows: list[dict] = []
    seen = None
    wall0 = time.perf_counter()
    simulated0 = sh.t
    for group in chunks(records):
        if track is None:
            sh.feed(group, clock)
        else:
            i, theta = _theta_at(track, i, group[-1][0])
            sh.feed(group, theta)
        if sh.win.last is not None and sh.win.last is not seen:
            seen = sh.win.last
            windows.append(seen)
    wall = time.perf_counter() - wall0
    return {
        "windows": windows,
        "rt": (sh.t - simulated0) / wall if wall > 0 else None,
        "skipped": len(sh.skipped),
        "masked": dict(sh.win.samples.masked),
    }


def raw_base(given: str) -> str:
    """The raw log's base from what was named: the base itself, the event log it sits beside (`link-….jsonl` -> `link-….jsonl.raw`), or
    either as a catalog id (under the state dir). No segment on either disk is SystemExit: a replay of nothing wrote "0 window(s)" and exit
    0, as if the machine had done nothing (#1048)."""
    roots = [Path(given)] + ([] if Path(given).is_absolute() else [paths.state_dir() / given])
    for named in roots:
        for base in (str(named), f"{named}.raw"):
            if segments(base):
                return base
    raise SystemExit(
        f"{given}: no raw segments (<base>.<n>[.gz]) here, at {given}.raw, or under the state dir {paths.state_dir()}"
    )


def events_of(base: str) -> list[dict]:
    """The event log beside the raw base (`<log>.raw` -> `<log>`, on either disk): its head (the session line) and every `calibration`
    and `clock` line."""
    log = Path(base.removesuffix(".raw"))
    for at in (log, *(f / log.name for f in storage.twins(log.parent))):
        try:
            with open(at, encoding="utf-8", errors="replace") as f:
                return [
                    d
                    for n, line in enumerate(f)
                    if (n < LOG_HEAD or '"kind": "calibration"' in line or '"kind": "clock"' in line)
                    and isinstance(d := _json(line), dict)
                ]
        except OSError:
            continue
    return []


def _json(line: str) -> object:
    try:
        return json.loads(line)
    except ValueError:
        return None


def calibration_of(events: list[dict], given: str | None) -> tuple[np.ndarray, list[tuple[float, np.ndarray]], dict]:
    """(the zero error, the later ones [(link time, zero error)], how they were chosen): the file given, else the revs the log's
    `calibration` events name, from the history: the first is the one the session opened with, each later one the host took at its time,
    on the raw records' clock (host/base/eventlog.py raw_time)."""
    if given is not None:
        return np.asarray(calib.load(given).zero_error, float), [], {"file": given}
    took = [e for e in events if e.get("kind") == "calibration" and e.get("rev") is not None]
    if not took:
        raise SystemExit("the log names no calibration rev (no `calibration` event): give --calibration FILE")
    from host.cal.calstore import CalStore  # lazy: the store's module brings the link's calibration model

    store = CalStore()

    def zero_of(rev: int) -> np.ndarray:
        try:
            doc = store.snapshot(rev)
        except KeyError:
            raise SystemExit(
                f"the log's calibration rev {rev} is not in this machine's history ({store.history_dir}): give --calibration FILE"
            ) from None
        return np.asarray(validate(doc).zero_error, float)

    first, later = int(took[0]["rev"]), took[1:]
    return (
        zero_of(first),
        [(raw_time(events, float(e["t"])), zero_of(int(e["rev"]))) for e in later],
        {"rev": first, "switched": [int(e["rev"]) for e in later]},
    )


def rig_from(events: list[dict], given: str | None) -> tuple[dict, dict]:
    """(the rig, how it was chosen): the file given, else the one the log's `session` event names by sha, when this machine serves it."""
    if given is not None:
        raw = Path(given).read_bytes()
        return json.loads(raw), {"file": given, "sha": calhist.digest(raw)}
    sha = next((e.get("rig_sha") for e in events if e.get("kind") == "session"), None)
    if not isinstance(sha, str):
        raise SystemExit(
            f"the log names no rig (its session event has no rig_sha: a log from before #1048): give --rig FILE (the served one: {paths.rig_json()})"
        )
    raw = pins.here(pins.RIG, sha)
    if raw is None:
        raise SystemExit(f"the log's rig (sha256 {sha[:12]}) is not the one served here: give --rig FILE")
    return json.loads(raw), {"sha": sha}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m host.shadow.replay", description=(__doc__ or "").splitlines()[0])
    ap.add_argument(
        "log", help="a link log's catalog id (links/link-….jsonl), its path, or a raw base (the .raw.N segments)"
    )
    ap.add_argument("--bench", action="store_true", help="print the simulated-per-wall rate")
    ap.add_argument("--mode", default="window", choices=("window", "free"))
    ap.add_argument("--calibration", default=None, help="a calibration file instead of the rev the log names")
    ap.add_argument("--rig", default=None, help="a rig JSON instead of the one the log names")
    a = ap.parse_args(argv)

    base = raw_base(a.log)
    events = events_of(base)
    rig, rig_said = rig_from(events, a.rig)
    cal, switches, cal_said = calibration_of(events, a.calibration)
    res = replay(read_raw(base), rig, cal, switches=switches, mode=a.mode)
    rt = res.pop("rt")  # (this run's speed: not part of the result)
    summary = card(res["windows"])
    out = Path(f"{base}.shadow.json")
    doc = {**res, "card": summary, "inputs": {"calibration": cal_said, "rig": rig_said}}
    durable.replace_file(
        out, json.dumps(doc, default=float).encode(), fullsync=False
    )  # a product: replay of the raw link log reproduces it
    print(f"{out}: {len(res['windows'])} window(s)" + (f", rt {rt:.2f}" if a.bench and rt else ""))
    print(card_text(summary, res, doc["inputs"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
