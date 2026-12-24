"""#341: what the recorded REAL data say about a SERVO42D drive that stops following F5 after Enable (the board's `drive does not follow F5` fault).

    uv run python -m host.analysis.followfault scan  LINKS_DIR... [--json F]      every such fault and every Enable in the event logs, per leg, with intervals
    uv run python -m host.analysis.followfault window RAW_BASE T0 T1 [--leg L]    one stretch of the raw link: frames, per-leg target/read, HEALTH deltas, the firmware's check replayed
    uv run python -m host.analysis.followfault enables RAW_BASE...                every Enable in the raw segments present: how each leg answered its first motion
    uv run python -m host.analysis.followfault plan LINK_JSONL...                 which raw segments hold those Enables (what to fetch)
    uv run python -m host.analysis.followfault tape TAPE [--leg L]                a tape's own view of the same run

What the link records, and what it does not: the raw log is the USB wire between the host and the G474 (host/link/wire.py), not the CAN buses.
Down it holds every TARGET (six crank angles, 800 Hz) and POWER; up, every STATUS (each leg's last 0x31 as a crank angle with its G474 stamp, the
drive states, the fault text), HEALTH (10 Hz counters) and FDIAG (what the drive's registers read at the fault, #1866; the event log's `follow_diag`
row, host/link/linkwatch.py; no firmware from before it sends one). It holds no F5 frame and no other drive reply: the F5s are made on the G474
from the TARGETs, and the drives are told `8C 00 00` at boot, so they send no reply to an F5 at all (firmware/g474/core/fw_boot.c; the status byte
the manual lists never exists in this system). The only per-F5 evidence is the position the drive reached.

The raw log's clock is the daemon's; the event log's `t` is the hub's, which on REAL started 0.5 to 2.2 s before it, by session (#1892).
Everything here is in raw time except `scan` and `plan` (event-log time; `scan` reports it as UTC wall through the log's `clock` lines)."""

from __future__ import annotations

import argparse
import bisect
import calendar
import gzip
import json
import math
import re
import statistics
import sys
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy import stats

from host.base import eventlog
from host.base.eventlog import DOWN, HEAD, UP
from host.link import reads as rd
from host.link import wire
from host.shadow.replay import raw_base
from host.tapes.runlog import RunLog

LEGS = 6
FOLLOW_TEXT = re.compile(
    r"leg (\d): drive does not follow F5 \((?:read still for (\d+) ms|reads within ([\d.]+) deg for (\d+) ms), "
    r"target moved ([\d.]+) deg(?:, the last (\d+) replies carried the same bytes)?\)"
)
MOVED = 0.02  # deg: a target that has moved this far from where it was at `on` has started a motion (the reads' own dither is ~0.003)
BREAK = 0.03  # deg: a read that has moved this far along the target's direction has left rest
EXCURSION = 0.5  # deg: the firmware's FW_FOLLOW_SPAN, the target travel a drive must answer


# ---------------------------------------------------------------------------------------------------------------- event logs


@dataclass
class Fault:
    log: str
    t: float  # event-log link s
    wall: float | None  # UTC epoch s
    leg: int
    variant: str  # `still`: the first check (read unchanged), `within`: the span check of 12-05 on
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
            if state not in ("on", "enabling"):
                enabling = None
            if state == "enabling":
                out.enables += 1
                out.per_log[path.name] = out.per_log.get(path.name, 0) + 1
                out.firmwares[fw] += 1
                enabling = t
            on_at = t if state == "on" else None
            m = FOLLOW_TEXT.match(e.get("fault") or "")
            if state == "fault" and m:
                wall = eventlog.wall_time(ev, t) or (None if start is None else start + t)
                out.faults.append(_fault_of(m, path.name, t, wall, fw, git, since_on))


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
        f"{sc.logs} event logs {paths[0].name} .. {paths[-1].name}; {sc.enables} Enables (`enabling`), {sc.enables_moving} stayed on >= 1 s; {sc.on_s / 3600:.1f} h in `on`"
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
            "on_hours": sc.on_s / 3600,
            "faults": [f.__dict__ for f in sc.faults],
        }
        Path(a.json).write_text(json.dumps(summary, indent=1))
    return 0


# ---------------------------------------------------------------------------------------------------------------- raw logs


@dataclass
class Frames:
    """The frames of one stretch of a raw link log, as arrays. Angles are crank degrees as the wire carries them."""

    tt: np.ndarray  # (n,) link s a TARGET was written
    tq: np.ndarray  # (n, 6)
    st: np.ndarray  # (m,) link s a STATUS arrived
    stamp: np.ndarray  # (m, 6) G474 s of each leg's last read
    sq: np.ndarray  # (m, 6)
    tgt: np.ndarray  # (m,) the G474's TARGET-applied count (mod 65536)
    state: list[str]
    fault: list[str | None]
    ht: np.ndarray = field(default_factory=lambda: np.zeros(0))
    health: dict[str, np.ndarray] = field(default_factory=dict)
    power: list[tuple[float, int, str]] = field(default_factory=list)
    reply: list[tuple[float, int, bool, str]] = field(default_factory=list)
    bad: int = 0

    @classmethod
    def empty(cls) -> "Frames":
        z = np.zeros(0)
        return cls(z, z, z, z, z, z, [], [])


HEALTH_CORE = ("f5_deferred", "f5_clipped", "stray", "bad_crc", "tx_refused")
HEALTH_LEG = ("asks", "misses", "skips", "slips", "giveups")


def _segment_bytes(p: Path) -> bytes:
    data = p.read_bytes()
    return gzip.decompress(data) if p.suffix == ".gz" else data


def _first_t(p: Path) -> float:
    with gzip.open(p, "rb") if p.suffix == ".gz" else p.open("rb") as f:
        head = f.read(HEAD.size)
    return HEAD.unpack(head)[0] if len(head) == HEAD.size else math.inf


def _records(base: Path, lo: float = -math.inf, hi: float = math.inf) -> Iterator[tuple[float, int, bytes]]:
    """The records of the segments that can hold link time lo..hi (a segment is skipped when the next one starts before lo or it starts after hi)."""
    segs = eventlog.segments(base)
    starts = [_first_t(p) for p in segs]
    for i, seg in enumerate(segs):
        if starts[i] > hi or (i + 1 < len(segs) and starts[i + 1] < lo):
            continue
        data = _segment_bytes(seg)
        at = 0
        while at + HEAD.size <= len(data):
            t, d, n_ = HEAD.unpack_from(data, at)
            at += HEAD.size
            if at + n_ > len(data):
                break
            yield t, d, data[at : at + n_]
            at += n_


def _feed(fr: Frames, ac: dict, dec: wire.Decoder, t: float, data: bytes) -> None:
    for m in dec.feed(data):
        if isinstance(m, wire.Target):
            ac["tt"].append(t)
            ac["tq"].append(np.degrees(m.q))
        elif isinstance(m, wire.StatusMsg):
            s = m.status
            ac["st"].append(t)
            ac["stamp"].append(np.asarray(s.t, float))
            ac["sq"].append(np.degrees(np.asarray(s.q, float)))
            ac["tgt"].append(m.tgt)
            fr.state.append(s.state)
            fr.fault.append(s.fault)
        elif isinstance(m, wire.HealthMsg):
            ac["ht"].append(t)
            ac["h"].append(m)
        elif isinstance(m, wire.PowerCmd):
            fr.power.append((t, m.seq, m.action))
        elif isinstance(m, wire.Reply):
            fr.reply.append((t, m.seq, bool(m.ok), m.text))


def _finish(fr: Frames, ac: dict, bad: int) -> None:
    fr.tt = np.array(ac["tt"])
    fr.tq = np.array(ac["tq"]).reshape(-1, LEGS)
    fr.st = np.array(ac["st"])
    fr.stamp = np.array(ac["stamp"]).reshape(-1, LEGS)
    fr.sq = np.array(ac["sq"]).reshape(-1, LEGS)
    fr.tgt = np.array(ac["tgt"])
    fr.bad = bad
    h = ac["h"]
    fr.ht = np.array(ac["ht"])
    for f in HEALTH_CORE:
        fr.health[f] = np.array([getattr(m, f) for m in h], np.int64)
    for f in HEALTH_LEG:
        fr.health[f] = np.array([getattr(m, f) for m in h], np.int64).reshape(-1, LEGS)
    for f in ("tec", "rec"):
        fr.health[f] = np.array([getattr(m, f) for m in h], np.int64).reshape(-1, 2)


def load(base: Path, windows: list[tuple[float, float]], *, down: bool = True) -> list[Frames]:
    """Decode the records inside each window of link time (a record outside every window is skipped unread). `down=False`: the up direction only."""
    out = [Frames.empty() for _ in windows]
    acc = [{"tt": [], "tq": [], "st": [], "stamp": [], "sq": [], "tgt": [], "ht": [], "h": []} for _ in windows]
    decs = [{DOWN: wire.Decoder(), UP: wire.Decoder()} for _ in windows]
    lo = min(w[0] for w in windows)
    hi = max(w[1] for w in windows)
    for t, d, data in _records(base, lo, hi):
        if t > hi:
            break
        if t < lo or (d == DOWN and not down):
            continue
        for k, (t0, t1) in enumerate(windows):
            if t0 <= t <= t1:
                _feed(out[k], acc[k], decs[k][d], t, data)
    for fr, ac, dec in zip(out, acc, decs, strict=True):
        _finish(fr, ac, dec[DOWN].bad + dec[UP].bad)
    return out


def fresh_reads(fr: Frames, leg: int) -> tuple[np.ndarray, np.ndarray]:
    """(link s a STATUS first carried it, crank deg) of the leg's distinct reads: a read is new when its G474 stamp moves."""
    keep = rd.fresh(fr.stamp[:, leg])
    return fr.st[keep], fr.sq[keep, leg]


def at(times: np.ndarray, values: np.ndarray, t):
    """The value of the newest sample at or before t (the first sample before the series starts)."""
    return values[max(int(np.searchsorted(times, t, side="right")) - 1, 0)]


def repeat_runs(q: np.ndarray) -> np.ndarray:
    """Length of each run of consecutive reads with identical value: the firmware's `same` counter (note_repeat) is the current run's length."""
    if len(q) == 0:
        return np.zeros(0, int)
    edges = np.r_[0, np.nonzero(np.diff(q) != 0)[0] + 1, len(q)]
    return np.diff(edges)


def firmware_check(fr: Frames, leg: int, t_from: float, t_to: float) -> list[float]:
    """Link s at which the firmware's follow check (host/link/reads.py follow_stalls) fires on this leg's recorded reads and targets."""
    t, q = fresh_reads(fr, leg)
    k = (t >= t_from) & (t <= t_to)
    g = (fr.tt >= t_from) & (fr.tt <= t_to)
    return rd.follow_stalls(t[k], np.radians(q[k]), fr.tt[g], np.radians(fr.tq[g, leg]))


def _leg_rows(fr: Frames, t1: float, ref: float) -> list[str]:
    first_fault = next(
        (t for t, s in zip(fr.st, fr.state, strict=True) if s == "fault"), t1
    )  # (after it the board holds: the check means nothing)
    o = [
        "per leg (changes from the first TARGET / first fresh read at or after the reference time):",
        "  leg  target   read  fresh  med/p99/max ms   changed  longest-same-run  last-same-run  firmware-check fires",
    ]
    for i in range(LEGS):
        t, q = fresh_reads(fr, i)
        keep = (t >= ref) & (t <= t1)
        t, q = t[keep], q[keep]
        gi = fr.tq[fr.tt >= ref, i]
        iv = np.diff(t) * 1e3
        runs = repeat_runs(q.astype(np.float32))
        fires = firmware_check(fr, i, ref, first_fault)
        o.append(
            f"  {i}  {gi[-1] - gi[0]:+8.3f} {q[-1] - q[0]:+7.3f}  {len(t):5d}  {np.median(iv):5.1f}/{np.percentile(iv, 99):5.1f}/{iv.max():5.1f}  "
            f"{int(np.sum(np.diff(q) != 0)):7d}  {runs.max():16d}  {runs[-1]:13d}  {', '.join(f'{x:.3f}' for x in fires) or '-'}"
        )
    return o


def _health_rows(fr: Frames) -> list[str]:
    o = ["", f"HEALTH counters, last minus first frame of the window ({fr.ht[-1] - fr.ht[0]:.2f} s):"]
    o.append(
        "  "
        + "  ".join(f"{k} {int(fr.health[k][-1] - fr.health[k][0])}" for k in HEALTH_CORE)
        + f"  tec max {fr.health['tec'].max(axis=0).tolist()} rec max {fr.health['rec'].max(axis=0).tolist()}"
    )
    o.append("  leg  " + "  ".join(f"{k:>7s}" for k in HEALTH_LEG))
    for i in range(LEGS):
        o.append(f"  {i}    " + "  ".join(f"{int(fr.health[k][-1, i] - fr.health[k][0, i]):7d}" for k in HEALTH_LEG))
    return o


def _header_rows(fr: Frames, t0: float, t1: float) -> list[str]:
    o = [
        f"window {t0:.3f}..{t1:.3f} (link s): {len(fr.tt)} TARGET, {len(fr.st)} STATUS, {len(fr.ht)} HEALTH, {fr.bad} frames that did not decode"
    ]
    if len(fr.tt) > 1:
        o.append(
            f"  TARGET spacing: median {np.median(np.diff(fr.tt)) * 1e3:.2f} ms, max {np.diff(fr.tt).max() * 1e3:.1f} ms"
        )
    if len(fr.tgt):
        applied = int((fr.tgt[-1] - fr.tgt[0]) % 65536)
        o.append(f"  G474 `tgt` (TARGETs applied) rose {applied} over the window; TARGETs written in it: {len(fr.tt)}")
    last = None
    for t, s, f in zip(fr.st, fr.state, fr.fault, strict=True):
        if (s, f) != last:
            o.append(f"  {t:.4f} state {s}" + (f": {f}" if f else ""))
            last = (s, f)
    for t, seq, a in fr.power:
        o.append(f"  {t:.4f} POWER {a} seq {seq}")
    return o


def window_report(fr: Frames, t0: float, t1: float, leg: int, ref: float, step: float) -> list[str]:
    o = _header_rows(fr, t0, t1) + [""] + _leg_rows(fr, t1, ref)
    if len(fr.ht) > 1:
        o += _health_rows(fr)
    o.append("")
    o.append(
        f"leg {leg} against the legs that were given the same target travel (same-sign twins differ by < 0.01 deg here); deg from the reference time:"
    )
    o.extend(series(fr, leg, ref, t1, step))
    return o


def series(fr: Frames, leg: int, t0: float, t1: float, step: float) -> list[str]:
    t, q = fresh_reads(fr, leg)
    base = (
        float(np.median(q[(t >= t0) & (t <= t0 + 0.1)]))
        if np.any((t >= t0) & (t <= t0 + 0.1))
        else float(q[np.searchsorted(t, t0)])
    )
    g0 = at(fr.tt, fr.tq[:, leg], t0 + 0.1)
    o = ["  time      target  read    lag     " + "  ".join(f"leg{j}:lag" for j in range(LEGS) if j != leg)]
    for x in np.arange(t0, t1, step):
        tg = at(fr.tt, fr.tq[:, leg], x) - g0
        rr = at(t, q, x) - base
        row = f"  {x:9.3f} {tg:+7.3f} {rr:+7.3f} {tg - rr:+7.3f}  "
        for j in range(LEGS):
            if j == leg:
                continue
            tj, qj = fresh_reads(fr, j)
            bj = (
                float(np.median(qj[(tj >= t0) & (tj <= t0 + 0.1)]))
                if np.any((tj >= t0) & (tj <= t0 + 0.1))
                else float(qj[np.searchsorted(tj, t0)])
            )
            gj = at(fr.tt, fr.tq[:, j], x) - at(fr.tt, fr.tq[:, j], t0 + 0.1)
            row += f"{gj - (at(tj, qj, x) - bj):+7.3f}  "
        o.append(row)
    return o


def cmd_window(a: argparse.Namespace) -> int:
    fr = load(Path(raw_base(a.base)), [(a.t0, a.t1)])[0]
    print("\n".join(window_report(fr, a.t0, a.t1, a.leg, a.ref if a.ref is not None else a.t0, a.step)))
    return 0


# ---------------------------------------------------------------------------------------------------------------- Enables


@dataclass
class Enable:
    t_cmd: float  # the first STATUS in `enabling`
    t_on: float
    t_end: float  # the first STATUS after `on` that is not `on`, or the end of what was decoded
    end_state: str
    fault: str | None


def find_enables(base: Path) -> list[Enable]:
    out: list[Enable] = []
    cur: Enable | None = None
    prev = None
    for t, d, data in _records(base):
        if d != UP:
            continue
        for m in _status_only(data):
            s = m.status.state
            if s != prev:
                if cur is not None and cur.t_on and s != "on" and cur.end_state == "":
                    cur.t_end, cur.end_state, cur.fault = t, s, m.status.fault
                if s == "enabling":
                    cur = Enable(t, 0.0, t, "", None)
                    out.append(cur)
                elif s == "on" and cur is not None and not cur.t_on:
                    cur.t_on = t
                prev = s
    return [e for e in out if e.t_on]


_DEC = wire.Decoder()


def _status_only(data: bytes):
    for m in _DEC.feed(data):
        if isinstance(m, wire.StatusMsg):
            yield m


def metrics(fr: Frames, e: Enable, t_stop: float, leg: int) -> dict | None:
    """How one leg answered the first motion after an Enable: the target travel at which its read left rest (`breakaway`), its lag behind the
    target when the target had travelled EXCURSION, how far its read had gone 0.3 s after that, and the target speed there. None: no motion >= EXCURSION."""
    g = (fr.tt >= e.t_on) & (fr.tt <= t_stop)
    tt, tq = fr.tt[g], fr.tq[g, leg]
    if len(tt) < 10:
        return None
    rel = tq - tq[0]
    big = np.nonzero(np.abs(rel) >= EXCURSION)[0]
    if len(big) == 0:
        return None
    sign = math.copysign(1.0, rel[big[0]])
    t_x = tt[big[0]]
    started = np.nonzero(np.abs(rel) >= MOVED)[0][0]
    t_m = tt[started]
    t, q = fresh_reads(fr, leg)
    pre = (t >= e.t_on + 0.1) & (t <= t_m)
    if pre.sum() < 3:
        return None
    base = float(np.median(q[pre][-10:]))
    after = (t > t_m) & (t <= t_x + 0.3)
    moved = sign * (q[after] - base)
    left = np.nonzero(moved >= BREAK)[0]
    breakaway = math.nan
    if len(left):
        breakaway = float(sign * (at(tt, rel, t[after][left[0]])))
    read_x = sign * (at(t, q, t_x) - base)
    read_x3 = sign * (at(t, q, t_x + 0.3) - base)
    v = abs(at(tt, rel, t_x + 0.05) - at(tt, rel, t_x - 0.05)) / 0.1
    return {
        "t_m": t_m - e.t_on,
        "breakaway": breakaway,
        "lag": EXCURSION - read_x,
        "read_after": read_x3,
        "speed": v,
        "tgt_after": abs(at(tt, rel, t_x + 0.3)),
    }


def _enable_rows(bases: list[str]) -> list[dict]:
    rows = []
    for b in bases:
        base = Path(raw_base(b))
        ens = find_enables(base)
        wins = [(e.t_on - 0.3, min(e.t_end, e.t_on + 30.0) + 0.5) for e in ens]
        if not wins:
            continue
        for e, w, fr in zip(ens, wins, load(base, wins), strict=True):
            legs = [metrics(fr, e, w[1], leg) for leg in range(LEGS)]
            rows.append(
                {
                    "log": base.name,
                    "t_on": e.t_on,
                    "end": e.end_state,
                    "dur": e.t_end - e.t_on,
                    "fault": e.fault,
                    "legs": legs,
                }
            )
    return rows


def _print_enable(r: dict) -> None:
    ok = [m for m in r["legs"] if m]
    head = f"{r['log']}  t_on {r['t_on']:.1f}  on {r['dur']:.1f} s -> {r['end']}"
    if not ok:
        print(f"{head}: no motion of {EXCURSION} deg")
        return
    print(f"{head}  v {statistics.median(m['speed'] for m in ok):.1f}  {r['fault'] or ''}")
    for leg, m in enumerate(r["legs"]):
        if m:
            print(
                f"    leg {leg}: breakaway {m['breakaway']:+.3f}  lag {m['lag']:+.3f}  +0.3 s {m['read_after']:+.3f} of {m['tgt_after']:.3f}"
            )


def cmd_enables(a: argparse.Namespace) -> int:
    rows = _enable_rows(a.bases)
    print(
        "per Enable (link s of the `on` STATUS); per leg: breakaway = target travel (deg) when the read left rest, lag = deg behind the target at "
        f"{EXCURSION} deg of target travel, +0.3 s = read travel 0.3 s later (the firmware faults below {rd.FOLLOW_MOVE} deg), v = target speed there (deg/s)"
    )
    for r in rows:
        _print_enable(r)
    print()
    for leg in range(LEGS):
        ms = [r["legs"][leg] for r in rows if r["legs"][leg]]
        if not ms:
            continue
        br = np.array([m["breakaway"] for m in ms])
        lag = np.array([m["lag"] for m in ms])
        print(
            f"leg {leg}: n {len(ms):2d}  breakaway deg median {np.nanmedian(br):.3f} max {np.nanmax(br):.3f}   lag at {EXCURSION} deg median {np.median(lag):.3f} max {lag.max():.3f}"
        )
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


# ---------------------------------------------------------------------------------------------------------------- tape


def cmd_tape(a: argparse.Namespace) -> int:
    run, rec = RunLog.read_tape(a.tape, frames=False)
    kinds = Counter(e.get("type") for e in rec.events)
    print(f"{a.tape}: {len(run.tick_t)} ticks over {run.tick_t[-1] - run.tick_t[0]:.2f} s, events {dict(kinds)}")
    print(f"  pins: {json.dumps({k: rec.header.get(k) for k in ('git', 'fw', 'cfg', 'machine')})}")
    for e in rec.events:
        if e.get("type") == "log":
            print(f"  {e['t']:.3f} {e['what']} {json.dumps(e['fields'])[:240]}")
    leg = a.leg
    t, q = run.reads(leg)
    print(f"leg {leg}: {len(t)} distinct reads, first {t[0]:.3f} last {t[-1]:.3f}")
    ages = run.read_ages()[:, leg]
    print(
        f"  read age (ms) median {np.nanmedian(ages) * 1e3:.1f} p95 {np.nanpercentile(ages, 95) * 1e3:.1f} max {np.nanmax(ages) * 1e3:.1f}"
    )
    sent = np.degrees(run.sent[:, leg])
    for x in np.arange(run.tick_t[0], run.tick_t[-1], a.step):
        i = int(np.searchsorted(run.tick_t, x))
        j = int(np.searchsorted(t, x, side="right")) - 1
        print(f"  {x:9.3f} sent {sent[i] - sent[0]:+8.3f} read {np.degrees(q[j] - q[0]):+8.3f}")
    print(f"  firmware check replayed on the tape: leg {leg} fires at {run.follow_stalls(leg)}")
    h = [e for e in rec.events if e.get("type") == "health"]
    if len(h) > 1:
        a0, a1 = h[0], h[-1]
        print(
            f"  HEALTH {len(h)} frames {a0['t']:.2f}..{a1['t']:.2f}: core "
            + ", ".join(f"{k} {a1['core'][k] - a0['core'][k]}" for k in a0["core"])
            + "; per leg "
            + ", ".join(f"{k} {[y - x for x, y in zip(a0['leg'][k], a1['leg'][k], strict=True)]}" for k in a0["leg"])
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("dirs", nargs="+")
    s.add_argument("--json")
    s.add_argument(
        "--span-from",
        default="link-20261205-121248.jsonl",
        help="first log (by name) whose Enables count for the span check's rate",
    )
    s.set_defaults(fn=cmd_scan)
    w = sub.add_parser("window")
    w.add_argument(
        "base", help="the raw log's base path (the event log's path; segments are `<base>.raw.<n>[.gz]` beside it)"
    )
    w.add_argument("t0", type=float)
    w.add_argument("t1", type=float)
    w.add_argument("--leg", type=int, default=1)
    w.add_argument("--ref", type=float, help="the reference time of the per-leg changes (default t0)")
    w.add_argument("--step", type=float, default=0.1)
    w.set_defaults(fn=cmd_window)
    e = sub.add_parser("enables")
    e.add_argument("bases", nargs="+")
    e.set_defaults(fn=cmd_enables)
    p = sub.add_parser("plan")
    p.add_argument("logs", nargs="+")
    p.set_defaults(fn=cmd_plan)
    t = sub.add_parser("tape")
    t.add_argument("tape")
    t.add_argument("--leg", type=int, default=1)
    t.add_argument("--step", type=float, default=0.25)
    t.set_defaults(fn=cmd_tape)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
