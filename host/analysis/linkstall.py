"""Health metric #8 (#1110 SC7): how the REAL hub kept its link to the board over a span of time. The link reader's silences (`thread_stall` of
`real-link`, host/base/stallwatch.py) of STALL_MS or more per hour of hub time and the longest; beside them the silences of the last TARGET
written with the drives on (`target`: what the G474 itself holds on), and the tick lateness the sessions closed with (`ticks`: p50, p99 and max
over each one's last 8,192 ticks, host/served/realrun.py jitter). The tick lateness never told a bad session from a good one (38 sessions to
12-14: p99 0.1-0.8 ms, max <= 29 ms, while the reader went silent up to 8.85 s), so it is listed, not counted.

    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.linkstall [--hours 24] [--json]

Read from the REAL event logs (`links/link-….jsonl` of the state dir and its offload twin, core/storage.twins; the raw segments are never
opened), one silence once: the watch reports a silence still open at 1 s (`open`) and again when it ends, and only the end is counted (the open
report still counts for the longest). Wall time is each event's link time through the log's own `clock` lines (host/base/eventlog.py wall_time);
a log from before those lines (2167b803e) is put on the wall by its name, the UTC second its link time 0 began (deploy/hooks/launch.sh).
A session is measured only when its log says a stall watch ran in it: a `stall_watch` line (the watch's own start: host/served/realrun.py, or the daemon's, host/rtclient/machine.py open) or
any silence event. One without is NOT MEASURED, never 0 (#1272: the Rust-era logs had no silence events and no watch line).
`tools/dailyreport.py` calls `daily` and prints `line`; nothing else computes this."""

from __future__ import annotations

import argparse
import calendar
import json
import re
import statistics
import sys
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core import paths, storage

STALL_MS = 250.0  # the G474 holds after this much host silence: FW_USB_QUIET (firmware/g474/core/fw_cfg.h)
READER = "real-link"  # the stall watch's name for the link reader's turn (host/link/linkcore.py beats)
TARGET = "target"  # and for the last TARGET written with the drives on
NAME = re.compile(r"link-(\d{8}-\d{6})\.jsonl$")
KINDS = re.compile(r'"kind": *"(clock|session|stall_watch|thread_stall|process_stall|ticks|rt_events_dropped)"')
WATCH_KINDS = (
    "stall_watch",
    "thread_stall",
    "process_stall",
)  # a session is measured when its log says a stall watch ran in it (the marker, or a silence)
PROCESS = "(process)"  # the key of the hub process's own run gaps (`process_stall`: no Python thread of the hub ran) among a session's silences
DAEMON = "(daemon watch)"  # the daemon's (`process_stall` who="rust": its watch thread woke late, link_watch.rs RunGap; the RT tick may have run)


@dataclass
class Session:
    """One REAL event log: its wall span, its silences [(wall s, ms, open, thermal level or None)] by watched name, and the `ticks` it closed with (None: still open)."""

    name: str
    start: float
    end: float
    silences: dict[str, list[tuple[float, float, bool, int | None]]] = field(default_factory=dict)
    ticks: dict[str, Any] | None = None
    ticks_at: float | None = None
    git: str = ""  # the deploy the hub ran (`deploy/<UTC stamp>-<sha>`, the session line's `git`)
    watched: bool = False  # a stall watch ran in it: its `stall_watch` line, or a silence event (none of them: not measured, never zero)
    # the daemon's events it could not queue to the host (`rt_events_dropped`, its running total: the largest seen), silences among them
    # (link_watch.rs pushes into the same ring): above 0, the session's counts are at least what it logged, never exact
    lost: int = 0


def _events(path: Path) -> Iterator[dict[str, Any]]:
    """The lines of the kinds read here (a substring test first: a day's health lines are most of the file), torn lines skipped."""
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if KINDS.search(line):
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict) and isinstance(event.get("t"), (int, float)):
                    yield event


def _last_t(path: Path) -> float | None:
    """The link time of the log's last whole line: a live session's health lines run on after its last event of the kinds read here."""
    with open(path, "rb") as f:
        f.seek(max(f.seek(0, 2) - 8192, 0))
        tail = f.read().decode("utf-8", errors="replace").splitlines()
    for line in reversed(tail):
        try:
            t = json.loads(line).get("t")
        except (ValueError, AttributeError):
            continue
        if isinstance(t, (int, float)):
            return float(t)
    return None


def _level(e: dict[str, Any]) -> int | None:
    """The SoC thermal pressure level a stall event carries (`thermal`: 0 nominal, 1 moderate, 2 heavy; host/base/stallctx.py); None: an older hub or not macOS."""
    level = e.get("thermal")
    return level if isinstance(level, int) else None


def _record(out: Session, e: dict[str, Any], wall: float) -> None:
    """One event of a session's log: a silence of a thread or of the whole process, or the ticks line it closed with."""
    if e["kind"] in WATCH_KINDS:
        out.watched = True
    if e["kind"] == "thread_stall" and isinstance(e.get("ms"), (int, float)):
        out.silences.setdefault(str(e.get("thread")), []).append((wall, float(e["ms"]), bool(e.get("open")), _level(e)))
    elif e["kind"] == "process_stall" and isinstance(e.get("ms"), (int, float)):
        key = DAEMON if e.get("who") == "rust" else PROCESS  # (not one quantity: a whole process, or one daemon thread)
        out.silences.setdefault(key, []).append((wall, float(e["ms"]), False, _level(e)))
    elif e["kind"] == "rt_events_dropped":
        n = e.get(
            "dropped"
        )  # (None: a total the daemon did not send, logged as None, never 0: a loss of unknown size, counted as one)
        out.lost = max(out.lost, n if isinstance(n, int) else 1)
    elif e["kind"] == "ticks" and e.get("n"):
        out.ticks, out.ticks_at = e, wall


def session(path: Path) -> Session | None:
    """`path` read as a REAL session, or None: another machine's log, or one with no clock to put it on the wall."""
    named = NAME.match(path.name)
    clock = (
        {"t": 0.0, "wall": float(calendar.timegm(time.strptime(named[1], "%Y%m%d-%H%M%S"))), "scale": 1.0}
        if named
        else None
    )
    out: Session | None = None
    real = None
    git = ""
    for e in _events(path):
        if e["kind"] == "clock":
            clock = e
            continue
        if e["kind"] == "session":
            real = str(e.get("machine", "")).startswith("real")
            git = str(e.get("git", ""))
        if clock is None:
            continue
        wall = clock["wall"] + (e["t"] - clock["t"]) / clock.get("scale", 1.0)
        if out is None:
            out = Session(path.name, wall, wall)
        out.end = max(out.end, wall)
        _record(out, e, wall)
    if out is None or not real:
        return None
    out.git = git
    if clock is not None and (last := _last_t(path)) is not None:
        out.end = max(out.end, clock["wall"] + (last - clock["t"]) / clock.get("scale", 1.0))
    return out


def logs(root: Path) -> list[Path]:
    """The event logs under `root`/links and its offload twin, one per name (the state dir's copy first)."""
    found: dict[str, Path] = {}
    here = root / "links"
    for folder in (here, *storage.twins(here, state=root)):
        if folder.is_dir():
            for p in sorted(folder.iterdir()):
                if NAME.match(p.name):
                    found.setdefault(p.name, p)
    return [found[n] for n in sorted(found)]


def _hours(of: Iterable[Session], since: float, until: float) -> float:
    return sum(min(s.end, until) - max(s.start, since) for s in of) / 3600


def _silences(of: list[Session], name: str, since: float, until: float) -> dict[str, Any]:
    """The silences of `name` inside [since, until) over the sessions `of`: those of STALL_MS or more that ended (count, per hub hour) and the longest;
    `at_least`: a session among them lost daemon events (`Session.lost`), so the count is a lower bound, not an exact one."""
    inside = [(ms, opened) for s in of for wall, ms, opened, _ in s.silences.get(name, []) if since <= wall < until]
    n = sum(1 for ms, opened in inside if ms >= STALL_MS and not opened)
    h = _hours(of, since, until)
    return {
        "n": n,
        "per_hour": round(n / h, 2) if h > 0 else None,
        "max_ms": max((ms for ms, _ in inside), default=0.0),
        "at_least": any(s.lost > 0 for s in of),
    }


def _by_thermal(kept: list[Session], name: str, since: float, until: float) -> dict[str, dict[str, Any]]:
    """The ended silences of STALL_MS or more of `name`, counted and with the longest, per thermal pressure level at the time ("?": none recorded). A
    correlation, not a cause: the level is what the OS posted, and the hub's own load moves it too."""
    out: dict[str, dict[str, Any]] = {}
    for s in kept:
        for wall, ms, opened, level in s.silences.get(name, []):
            if since <= wall < until and ms >= STALL_MS and not opened:
                row = out.setdefault("?" if level is None else str(level), {"n": 0, "max_ms": 0.0})
                row["n"] += 1
                row["max_ms"] = max(row["max_ms"], ms)
    return dict(sorted(out.items()))


def _deploys(kept: list[Session], since: float, until: float) -> list[dict[str, Any]]:
    """The sessions of one deploy together, in the order they began: where a fix reached REAL shows as the step between two rows."""
    rows = []
    for git in dict.fromkeys(s.git for s in sorted(kept, key=lambda s: s.start)):
        of = [s for s in kept if s.git == git]
        rows.append(
            {
                "git": git or "(unknown)",
                "hours": round(_hours(of, since, until), 2),
                "reader": _silences(of, READER, since, until),
                "process": _silences(of, PROCESS, since, until),
                "daemon_watch": _silences(of, DAEMON, since, until),
            }
        )
    return rows


def _ticks(kept: list[Session], since: float, until: float) -> dict[str, Any] | None:
    """The tick lateness the sessions closed with inside the span (p50: median over sessions; p99, max: the worst)."""
    closed = [s.ticks for s in kept if s.ticks is not None and s.ticks_at is not None and since <= s.ticks_at < until]
    if not closed:
        return None
    return {
        "sessions": len(closed),
        "p50_ms": round(statistics.median(t["p50_ms"] for t in closed), 3),
        "p99_ms": round(max(t["p99_ms"] for t in closed), 3),
        "max_ms": round(max(t["max_ms"] for t in closed), 1),
    }


def health(sessions: Iterable[Session], since: float, until: float) -> dict[str, Any]:
    """Metric #8 over [since, until): sessions, hub hours, the reader's silences of STALL_MS or more (count, per hour, the longest of any
    length), the same for `target` and for the whole process, each deploy's own, and the closing tick lateness. Only the measured sessions
    (a stall watch ran in them) count: with none, the silences are None (not measured), never 0."""
    kept = [s for s in sessions if s.end >= since and s.start < until]
    of = [s for s in kept if s.watched]
    base: dict[str, Any] = {"sessions": len(kept), "measured": len(of), "ticks": _ticks(kept, since, until)}
    if not of:
        return base | {
            "hours": None,
            "reader": None,
            "target": None,
            "process": None,
            "daemon_watch": None,
            "thermal": None,
            "deploys": [],
        }
    return base | {
        "hours": round(_hours(of, since, until), 2),
        "reader": _silences(of, READER, since, until),
        "target": _silences(of, TARGET, since, until),
        "process": _silences(of, PROCESS, since, until),
        "daemon_watch": _silences(of, DAEMON, since, until),
        "thermal": {
            "reader": _by_thermal(of, READER, since, until),
            "process": _by_thermal(of, PROCESS, since, until),
            "daemon_watch": _by_thermal(of, DAEMON, since, until),
        },
        "deploys": _deploys(of, since, until),
    }


def daily(root: Path | None = None, now: float | None = None, hours: float = 24.0) -> dict[str, Any]:
    """Metric #8 of the last `hours` from the logs of the state dir `root` (default the configured one). A log last written before the span
    is not opened."""
    until = time.time() if now is None else now
    since = until - hours * 3600
    found = [p for p in logs(root or paths.state_dir()) if p.stat().st_mtime >= since]
    return health([s for p in found if (s := session(p)) is not None], since, until) | {"since": since, "until": until}


def _n(x: dict[str, Any]) -> str:
    """A count as the report says it: `>= n` where a session lost daemon events (a lower bound), else `n`."""
    return f">={x['n']}" if x.get("at_least") else str(x["n"])


def line(d: dict[str, Any]) -> str:
    """One line for the daily report."""
    if not d["sessions"]:
        return "no REAL hub session in the span"
    k = d["ticks"]
    tick = "no session closed" if k is None else f"p50 {k['p50_ms']:g} p99 {k['p99_ms']:g} max {k['max_ms']:g} ms"
    if not d["measured"]:
        return (
            f"link reader silences NOT MEASURED: {d['sessions']} REAL hub session(s) in the span, none with a stall watch "
            f"(no stall_watch line, no silence event); ticks {tick}"
        )
    r, t = d["reader"], d["target"]
    rate = "-" if r["per_hour"] is None else f"{r['per_hour']:g}/h"
    p, w = d["process"], d["daemon_watch"]
    unmeasured = d["sessions"] - d["measured"]
    span = f"{d['measured']} session(s)" + (f" ({unmeasured} NOT MEASURED)" if unmeasured else "")
    head = (
        f"link reader (thread) silent >= {STALL_MS:g} ms: {_n(r)} ({rate}, longest {r['max_ms']:.0f} ms) over {d['hours']:g} h of {span}; "
        f"whole process not run: {_n(p)} ({'-' if p['per_hour'] is None else f'{p["per_hour"]:g}/h'}, longest {p['max_ms']:.0f} ms); "
        f"daemon watch thread woke >= {STALL_MS:g} ms late: {_n(w)} ({'-' if w['per_hour'] is None else f'{w["per_hour"]:g}/h'}, "
        f"longest {w['max_ms']:.0f} ms); "
        f"drives-on TARGET gaps >= {STALL_MS:g} ms: {_n(t)} (longest {t['max_ms']:.0f} ms); ticks {tick}"
    )
    rows = [
        f"    deploy {x['git']}: {x['hours']:g} h, thread {_n(x['reader'])} ({x['reader']['per_hour']}/h, max {x['reader']['max_ms']:.0f} ms), "
        f"process {_n(x['process'])} ({x['process']['per_hour']}/h, max {x['process']['max_ms']:.0f} ms), "
        f"daemon watch {_n(x['daemon_watch'])} ({x['daemon_watch']['per_hour']}/h, max {x['daemon_watch']['max_ms']:.0f} ms)"
        for x in d["deploys"]
    ]
    th = d.get("thermal") or {}
    heat = [
        f"    thermal level at the stall ({k}): "
        + (", ".join(f"{lv}: {v['n']} (max {v['max_ms']:.0f} ms)" for lv, v in th[k].items()) or "none")
        for k in ("reader", "process", "daemon_watch")
        if k in th
    ]
    lost = (
        ["    daemon events lost (rt_events_dropped): the counts marked >= are at least what was logged, never exact"]
        if r.get("at_least")
        else []
    )
    return "\n".join([head, *lost, *rows, *heat])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m host.analysis.linkstall", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--hours", type=float, default=24.0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    d = daily(hours=a.hours)
    print(json.dumps(d) if a.json else line(d))
    return 0


if __name__ == "__main__":
    sys.exit(main())
