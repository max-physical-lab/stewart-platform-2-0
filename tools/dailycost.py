"""D, the cost of change (#1337): two numbers, each with its 7-day trend, recomputed for each local day from the raw sources, because the saved
daily files hold 24 h rolling values. Tests red on main: the open `test-health` issues, replayed from the sweep's createdAt and closedAt. Lint
gate: the passing `tools/lint.sh` runs' seconds (p50), queue wait excluded. A day with no source reads "not measured: <why>", never 0."""

from __future__ import annotations

import statistics
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from tools.dailymeasure import measure, nm, unmeasured

DAYS = 7
TEST_HEALTH = "test-health"
SPECS = (  # block key, label, value format, unit
    ("tests_red", "tests red on main (open test-health issues)", "{:d}", ""),
    ("lint_p50_s", "lint gate run p50 (passing runs, queue wait excluded)", "{:.0f}", " s"),
)


def local_days(now: datetime) -> list[str]:
    """The DAYS local dates ending today, oldest first (YYYY-MM-DD)."""
    today = now.astimezone().date()
    return [(today - timedelta(days=k)).isoformat() for k in range(DAYS - 1, -1, -1)]


def day_end(day: str) -> float:
    """The instant a local day ends: its next local midnight, in epoch seconds."""
    return (datetime.fromisoformat(day) + timedelta(days=1)).timestamp()


def local_day(ts: float) -> str:
    return datetime.fromtimestamp(ts).date().isoformat()


def _epoch(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def red_at(issues: list[dict[str, Any]], t: float) -> list[int]:
    """The numbers of the `test-health` issues open at the instant t: created by then, and not closed by then.
    A close at exactly t counts as closed."""
    out = []
    for i in issues:
        names = [n["name"] for n in i["labels"]["nodes"]]
        closed = i["closedAt"]
        if TEST_HEALTH in names and _epoch(i["createdAt"]) <= t and (closed is None or _epoch(closed) > t):
            out.append(i["number"])
    return sorted(out)


def lint_p50(runs: list[dict[str, Any]], day: str, cut: float) -> float | str:
    """The median run seconds of the day's passing `tools/lint.sh` runs since the tiered cut.
    The lint block reads the same runs over 24 h."""
    xs = [float(r["run_s"]) for r in runs if r["rc"] == 0 and r["at"] >= cut and local_day(r["at"]) == day]
    if not xs:
        return nm("no passing tools/lint.sh run that day, since the tiered lint (#1031)")
    return statistics.median(xs)


def _trend(days: list[str], value_of: Callable[[str], Any]) -> list[dict[str, Any]]:
    return [{"day": d, "value": value_of(d)} for d in days]


def _tests_red(swept: list[dict[str, Any]], days: list[str], now: datetime) -> dict[str, Any]:
    return {
        "numbers": red_at(swept, now.timestamp()),
        "trend": _trend(days, lambda d: len(red_at(swept, day_end(d)))),
    }


def _lint(runs: list[dict[str, Any]], days: list[str], cut: float) -> dict[str, Any]:
    return {"trend": _trend(days, lambda d: lint_p50(runs, d, cut))}


def _from_rows(rows: list[dict[str, Any]] | str, why: str, fn: Callable[[list[dict[str, Any]]], Any]) -> Any:
    """One block read from one source: the source's reason when it was not read (a string); else fn(rows)."""
    if isinstance(rows, str):
        return rows
    return measure(why, partial(fn, rows))


def _lint_block(runs: list[dict[str, Any]] | str, cut: float | str, days: list[str]) -> Any:
    """The lint block: the runs since the tiered cut; the cut's reason when this checkout lacks that commit."""
    if isinstance(cut, str):
        return cut
    if isinstance(runs, str):
        return runs
    return measure("no tools/lint.sh runs", partial(_lint, runs, days, cut))


def collect(
    now: datetime,
    swept: list[dict[str, Any]] | str,
    lint_rows: list[dict[str, Any]] | str,
    lint_cut: float | str,
) -> dict[str, Any]:
    """The two blocks, oldest day first: {"trend": [{"day", "value"}, ...]}; tests_red also names the numbers open now.
    Each block reads only its own sources: a source that cannot be read is that block's reason, and the other blocks still read."""
    days = local_days(now)
    return {
        "tests_red": _from_rows(swept, "the GitHub sweep gave no numbers", lambda rows: _tests_red(rows, days, now)),
        "lint_p50_s": _lint_block(lint_rows, lint_cut, days),
    }


def _value(v: Any, fmt: str, unit: str = "") -> str:
    return "n/m" if unmeasured(v) else fmt.format(v) + unit


def line(block: dict[str, Any] | str) -> list[str]:
    """D: a header, then one line per number: its value now, its 7-day trend oldest first ("n/m": a day not measured), and each
    distinct "not measured" reason once, after the numbers."""
    if isinstance(block, str):
        return [f"D Cost of change: {block}"]
    out = ["D Cost of change (7 days, newest last):"]
    reasons: list[str] = []
    for key, label, fmt, unit in SPECS:
        b = block[key]
        if unmeasured(b):
            out.append(f"  {label}: {b}")
            continue
        head = " (" + ", ".join(f"#{n}" for n in b["numbers"]) + ")" if b.get("numbers") else ""
        trend = b["trend"]
        now_txt = _value(trend[-1]["value"], fmt, unit)
        week = " ".join(_value(t["value"], fmt) for t in trend)
        out.append(f"  {label}: {now_txt}{head}; 7 d: {week}")
        reasons += [t["value"] for t in trend if unmeasured(t["value"])]
    return [*out, *(f"  {r}" for r in dict.fromkeys(reasons))]
