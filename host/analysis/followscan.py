"""#341: every `drive does not follow F5` fault and every Enable of the REAL event logs, and the raw segments that hold them (the commands `scan` and `plan` of
host/analysis/followfault.py, which reads those segments). Times are the event log's, `scan` reports them as UTC wall through the log's `clock` lines."""

from __future__ import annotations

import argparse
import bisect
import calendar
import json
import math
import re
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy import stats

from host.base import eventlog
from host.base.machines import const

LEGS = 6
FOLLOW_TEXT = re.compile(
    r"leg (\d): drive does not follow F5 \((?:read still for (\d+) ms|reads within ([\d.]+) deg for (\d+) ms), "
    r"target moved ([\d.]+) deg(?:, the last (\d+) replies carried the same bytes)?\)"
)
CHECK_TEXT = re.compile(
    r"leg (\d): drive does not follow the check stroke of the Enable \(its motor ([\d.]+) deg behind"
)  # (firmware/g474/core/fw_prove.c, from 12-25 on: the Enable's own check)
ONE_STROKE = (
    const("PROVE_T") + 0.2
)  # s: an `enabling` longer than this made its check stroke more than once: a leg was enabled again (one stroke: 0.05 more)


@dataclass
class Fault:
    log: str
    t: float  # event-log link s
    wall: float | None  # UTC epoch s
    leg: int
    variant: str  # `still`: the first check (read unchanged), `within`: the span check of 12-05 on, `enable`: the check stroke of an Enable (moved: how far behind it)
    ms: int
    span: float | None  # deg, the reads' span (`within` only)
    moved: float  # deg, the target travel the message names
    same: int | None  # replies with identical 0x31 bytes at the fault (messages since 12-14 only)
    fw: str | None
    git: str | None
    since_on: float | None  # s from the last `on` to the fault


@dataclass
class Scan:
    logs: int = 0
    enables: int = 0  # `enabling` states: an Enable from `off` (F3 1, then 0x92 and the hold F5 for every leg)
    enables_moving: int = 0  # of them, those that stayed `on` for at least 1 s
    enables_again: int = (
        0  # of them, those `enabling` for longer than ONE_STROKE: the board enabled a leg that did not follow again
    )
    on_s: float = 0.0
    faults: list[Fault] = field(default_factory=list)
    firmwares: Counter = field(default_factory=Counter)  # fw hex -> Enables
    per_log: dict[str, int] = field(default_factory=dict)  # log name -> Enables in it


def _lines(path: Path) -> Iterator[dict]:
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue  # (the last line of a log cut by a crash)


def _name_wall(name: str) -> float | None:
    """UTC epoch s of the second a log's link time 0 began, from its name (a log from before the `clock` lines has nothing else)."""
    m = re.match(r"link-(\d{8})-(\d{6})\.jsonl", name)
    return None if m is None else calendar.timegm(time.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S"))


def _fault_of(m: re.Match, name: str, t: float, wall: float | None, fw, git, since_on) -> Fault:
    leg, still, span, ms, moved, same = m.groups()
    return Fault(
        name,
        t,
        wall,
        int(leg),
        "still" if still else "within",
        int(still or ms),
        float(span) if span else None,
        float(moved),
        None if same is None else int(same),
        fw,
        git,
        since_on,
    )


def _faults_of(text: str, name: str, t: float, wall: float | None, fw, git, since_on: float | None) -> list[Fault]:
    """The follow fault this fault's text names, if it is one."""
    if m := FOLLOW_TEXT.match(text):
        return [_fault_of(m, name, t, wall, fw, git, since_on)]
    if m := CHECK_TEXT.match(text):
        return [Fault(name, t, wall, int(m[1]), "enable", 0, None, float(m[2]), None, fw, git, None)]
    return []


def _leave_enabling(out: Scan, state: str, t: float, on_at: float | None, enabling: float | None) -> None:
    if on_at is None and enabling is not None and state != "enabling" and t - enabling > ONE_STROKE:
        out.enables_again += 1


def _leave_on(out: Scan, state: str, t: float, on_at: float | None, enabling: float | None) -> None:
    if on_at is None or state == "on":
        return
    out.on_s += t - on_at
    if enabling is not None and t - on_at >= 1.0:
        out.enables_moving += 1


def scan_log(path: Path, out: Scan) -> None:
    ev = list(_lines(path))
    out.logs += 1
    start = _name_wall(path.name)
    fw, git = eventlog.first_firmware(ev), None
    on_at: float | None = None
    enabling: float | None = None
    for e in ev:
        kind = e.get("kind")
        if kind == "session":
            git = e.get("git")
        elif kind == "firmware":
            fw = eventlog.firmware_id(e)
        elif kind == "state":
            state, t = e.get("state") or "", e["t"]
            since_on = None if on_at is None else t - on_at
            _leave_on(out, state, t, on_at, enabling)
            _leave_enabling(out, state, t, on_at, enabling)
            if state not in ("on", "enabling"):
                enabling = None
            if state == "enabling":
                out.enables += 1
                out.per_log[path.name] = out.per_log.get(path.name, 0) + 1
                out.firmwares[fw] += 1
                enabling = t
            on_at = t if state == "on" else None
            if state == "fault":
                wall = eventlog.wall_time(ev, t) or (None if start is None else start + t)
                out.faults += _faults_of(e.get("fault") or "", path.name, t, wall, fw, git, since_on)


def _cp(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Clopper-Pearson interval of k events in n trials."""
    lo = 0.0 if k == 0 else stats.beta.ppf(alpha / 2, k, n - k + 1)
    hi = 1.0 if k == n else stats.beta.ppf(1 - alpha / 2, k + 1, n - k)
    return float(lo), float(hi)


def _max_count_p(counts: list[int]) -> float:
    """P(the busiest leg has at least this many of n faults | each fault falls on a uniformly random leg), exact over all compositions."""
    n, top = sum(counts), max(counts)
    if n == 0:
        return math.nan
    logf = [math.lgamma(i + 1) for i in range(n + 1)]

    def rec(left: int, parts: int, hit: bool) -> float:
        if parts == 1:
            ok = hit or left >= top
            return math.exp(-logf[left]) if ok else 0.0
        s = 0.0
        for k in range(left + 1):
            s += math.exp(-logf[k]) * rec(left - k, parts - 1, hit or k >= top)
        return s

    return rec(n, LEGS, False) * math.exp(logf[n]) / LEGS**n


def report_counts(title: str, faults: list[Fault], enables: int) -> list[str]:
    counts = [sum(f.leg == i for f in faults) for i in range(LEGS)]
    n = len(faults)
    out = [f"{title}: {n} faults over {enables} Enables"]
    for i, k in enumerate(counts):
        lo, hi = _cp(k, enables)
        out.append(
            f"  leg {i} (CAN ID {i + 1}, FDCAN{2 if i < 3 else 1}): {k:2d}  per Enable {k / enables:.4f}  95% CP [{lo:.4f}, {hi:.4f}]"
        )
    if n:
        lo, hi = _cp(n, enables * LEGS)
        out.append(f"  all legs: {n / (enables * LEGS):.5f} per leg-Enable  95% CP [{lo:.5f}, {hi:.5f}]")
        busiest = int(np.argmax(counts))
        out.append(
            f"  busiest leg {busiest} ({max(counts)} of {n}): exact P(some leg has >= {max(counts)} of {n} | uniform) = {_max_count_p(counts):.3f}; "
            f"leg 1 specifically: binomial P(>= {counts[1]} of {n} | p=1/6) = {stats.binom.sf(counts[1] - 1, n, 1 / 6):.3f}"
        )
        buses = [sum(counts[:3]), sum(counts[3:])]
        out.append(f"  FDCAN2 (legs 0-2) {buses[0]}, FDCAN1 (legs 3-5) {buses[1]}")
    return out


def utc(w: float | None) -> str:
    return "?" if w is None else time.strftime("%m-%d %H:%M:%S", time.gmtime(w))


def _print_faults(sc: Scan, paths: list[Path]) -> None:
    print(
        f"{sc.logs} event logs {paths[0].name} .. {paths[-1].name}; {sc.enables} Enables (`enabling`), {sc.enables_moving} stayed on >= 1 s, {sc.enables_again} took longer than one check stroke (a leg enabled again); {sc.on_s / 3600:.1f} h in `on`"
    )
    print("Enables by firmware (the build the log's `firmware` line named):", dict(sc.firmwares))
    print()
    print(
        "log                         wall (UTC)   leg  check   reads-span  ms    moved  same  fw          since-on  deploy"
    )
    for f in sc.faults:
        print(
            f"{f.log:27s} {utc(f.wall)}  {f.leg}    {f.variant:6s} {'' if f.span is None else f'{f.span:5.2f}':>6s}   {f.ms:6d} {f.moved:6.2f} {'' if f.same is None else f.same:>4}  "
            f"{f.fw or '?':10s} {'' if f.since_on is None else f'{f.since_on:7.2f}':>7s}  {f.git or ''}"
        )
    print()


def cmd_scan(a: argparse.Namespace) -> int:
    paths = sorted({p for d in a.dirs for p in Path(d).glob("link-*.jsonl")}, key=lambda p: p.name)
    sc = Scan()
    for p in paths:
        scan_log(p, sc)
    _print_faults(sc, paths)
    after = sum(n for log, n in sc.per_log.items() if log >= a.span_from)
    sets = {
        f"A every fault, all {sc.enables} Enables": (sc.faults, sc.enables),
        f"B span check (`reads within`, committed 12-05 07:44 UTC), Enables of logs >= {a.span_from}": (
            [f for f in sc.faults if f.variant == "within"],
            after,
        ),
        "C B without the 12-12 23:57 triple (#755: starved reads, per the issue)": (
            [f for f in sc.faults if f.variant == "within" and not f.log.startswith("link-20261212-235723")],
            after,
        ),
    }
    for title, (fs, n) in sets.items():
        print("\n".join(report_counts(title, fs, n)))
        print()
    if a.json:
        summary = {
            "logs": sc.logs,
            "enables": sc.enables,
            "enables_on_1s": sc.enables_moving,
            "enables_again": sc.enables_again,
            "on_hours": sc.on_s / 3600,
            "faults": [f.__dict__ for f in sc.faults],
        }
        Path(a.json).write_text(json.dumps(summary, indent=1))
    return 0


def cmd_plan(a: argparse.Namespace) -> int:
    """For each Enable followed by a `move`, the raw segments to fetch: the one the event-log time falls in (and the next, near a boundary)."""
    for p in a.logs:
        ev = list(_lines(Path(p)))
        clocks = [(e["t"], e["segment"]) for e in ev if e.get("kind") == "clock"]
        if not clocks:
            print(f"{Path(p).name}: no clock lines (a hub-era log): segments by first-record time only")
            continue
        times = [c[0] for c in clocks]
        for e in ev:
            if e.get("kind") == "state" and e.get("state") == "enabling":
                lo = clocks[max(bisect.bisect_right(times, e["t"] - 3) - 1, 0)][1]
                hi = clocks[max(bisect.bisect_right(times, e["t"] + 15) - 1, 0)][1]
                print(f"{Path(p).name} enabling at {e['t']:.1f}: segments {sorted({lo, hi})}")
    return 0
