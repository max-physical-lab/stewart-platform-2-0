"""The daily report's numbers that read the scheduler's own records (tools/dailyreport.py): what the test suite cost in CPU-seconds, how the queue
and the machines did before and after felix leaving the jobdesk executor pool (POOL_EXIT_AT), and the issues' net change per label. One source each: the jobdesk
ledger (`~/.local/state/jobdesk/ledger.jsonl`), its cloud ledger (`cloud-costs.jsonl`), felix's hourly bench logs (`bench/felix-<hour>.jsonl[.gz]`,
read over ssh: they live where the load is) and the issues swept by number (tools/debtreport.py)."""

from __future__ import annotations

import json
import re
import shlex
import statistics
import subprocess
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from core import paths


POOL_EXIT_AT = datetime(
    2026, 12, 14, 22, 40, tzinfo=UTC
)  # the user's change of 12-15 (local): felix is out of the jobdesk executor pool, temporarily: it keeps its services and takes no executions (Agent0, 2026-12-15)
SHORT_RUN_S = 180.0  # "short" tasks: the ones whose queue wait is felt (3 min)
HOUR = 3600
SAMPLE = re.compile(
    r'"t": ([0-9.]+), "dt": [0-9.]+, "load": \[([0-9.]+)'
)  # what the ssh read keeps of each bench line: its time and the 1-minute load


def _state() -> Path:
    from tools.dailyreport import jobdesk_dir  # one definition of where the jobdesk state is

    return jobdesk_dir()


def ledger() -> list[dict[str, Any]]:
    try:
        rows = [json.loads(line) for line in (_state() / "ledger.jsonl").read_text().splitlines() if line.strip()]
    except (OSError, ValueError):
        return []
    return [r for r in rows if {"at", "run_s"} <= r.keys()]


def _p90(xs: list[float]) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, int(0.9 * len(s)))]


def suite_cpu(now: float, rows: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """The CPU-seconds of the stewart test tasks that ended in the last 24 h (cores held x seconds run), their number, and the slowest."""
    rows = ledger() if rows is None else rows
    mine = [
        r
        for r in rows
        if "stewart-platform-2-0::" in str(r.get("key", ""))
        and "test-one.sh" in str(r["key"])
        and now - 86400 <= r["at"] <= now
    ]
    if not mine:
        return None
    cpu = [float(r.get("cores") or 0.0) * float(r["run_s"]) for r in mine]
    return {
        "tasks": len(mine),
        "cpu_s": round(sum(cpu)),
        "run_h": round(sum(float(r["run_s"]) for r in mine) / HOUR, 2),
        "max_run_s": round(max(float(r["run_s"]) for r in mine)),
    }


def short_waits(rows: list[dict[str, Any]], since: float, until: float) -> dict[str, Any]:
    """The queue wait of the tasks of SHORT_RUN_S or less that ended in [since, until)."""
    w = [
        float(r["wait_s"])
        for r in rows
        if since <= r["at"] < until and float(r["run_s"]) <= SHORT_RUN_S and r.get("wait_s") is not None
    ]
    return {
        "n": len(w),
        "median_s": round(statistics.median(w), 1) if w else None,
        "p90_s": round(_p90(w), 1) if w else None,
    }


def cloud_usd(since: float, until: float) -> float:
    """What the rented nodes cost inside [since, until): the dollars an hour of each, times the part of its life that falls in the span."""
    try:
        rows = [json.loads(line) for line in (_state() / "cloud-costs.jsonl").read_text().splitlines() if line.strip()]
    except (OSError, ValueError):
        return 0.0
    total = 0.0
    for r in rows:
        end = float(r.get("ended") or until)
        total += float(r.get("usd_h", 0.0)) * max(0.0, min(end, until) - max(float(r["launched"]), since)) / HOUR
    return round(total, 3)


def kept_on_one_mac(rows: list[dict[str, Any]], since: float, until: float) -> dict[str, Any]:
    """The waits of the tasks that ended in [since, until) under the scheduler's own causes: "pinned" (kept on one Mac: a host outside the task's
    places had room), of it the part on tasks with no run.sh where they started (via null: they cannot ship), and "bench" (room on felix that its
    REAL bench kept off); and the hours the rented nodes ran."""
    mine = [r for r in rows if since <= float(r["at"]) < until]

    def waited(r: dict[str, Any], cause: str) -> float:
        return float((r.get("waited") or {}).get(cause) or 0.0)

    rented = [r for r in mine if r.get("where") not in (None, "oscar", "felix")]
    return {
        "pinned_h": round(sum(waited(r, "pinned") for r in mine) / HOUR, 2),
        "unshippable_h": round(sum(waited(r, "pinned") for r in mine if "via" in r and r["via"] is None) / HOUR, 2),
        "bench_h": round(sum(waited(r, "bench") for r in mine) / HOUR, 2),
        "rented_tasks": len(rented),
        "rented_run_h": round(sum(float(r.get("run_s") or 0.0) for r in rented) / HOUR, 2),
    }


def felix_load(since: float, until: float) -> dict[str, Any] | None:
    """felix's 1-minute load over [since, until): median, p90 and max of the bench log's samples; None when felix cannot be read."""
    days = sorted(
        {datetime.fromtimestamp(t, UTC).strftime("%Y%m%d") for t in (since, until - 1)}
    )  # (a file is named for the hour or the restart it began at)
    script = (
        "cd ~/.local/state/jobdesk/bench && for f in "
        + " ".join(f"felix-{d}T*" for d in days)
        + '; do [ -f "$f" ] && zcat -f "$f" | grep -ao \'^{"t": [0-9.]*, "dt": [0-9.]*, "load": \\[[0-9.]*\'; done'
    )
    try:
        target = paths.ssh("felix")
        out = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", target, "sh -c " + shlex.quote(script)],
            capture_output=True,
            text=True,
            timeout=60,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    loads = [float(m[2]) for m in SAMPLE.finditer(out) if since <= float(m[1]) < until]
    return (
        {
            "n": len(loads),
            "median": round(statistics.median(loads), 1),
            "p90": round(_p90(loads), 1),
            "max": round(max(loads), 1),
        }
        if loads
        else None
    )


def pool_exit(now: float, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Before = the 24 h up to POOL_EXIT_AT, after = since it: felix's load, the short tasks' wait, the cloud dollars and the waits kept on one Mac
    (after: so far)."""
    rows = ledger() if rows is None else rows
    cut = POOL_EXIT_AT.timestamp()
    spans = {"before": (cut - 86400, cut), "after": (cut, max(now, cut))}
    return {
        "cut": POOL_EXIT_AT.isoformat(),
        **{
            k: {
                "hours": round((b - a) / HOUR, 1),
                "load1": felix_load(a, b),
                "short_wait": short_waits(rows, a, b),
                "cloud_usd": cloud_usd(a, b),
                "kept": kept_on_one_mac(rows, a, b) if rows else None,
            }
            for k, (a, b) in spans.items()
        },
    }


def by_label(issues: list[dict], since: datetime) -> dict[str, list[int]]:
    """{label: [opened, closed, open now]} of the swept issues; the opened and closed are those since `since`."""
    out: dict[str, Counter] = {"opened": Counter(), "closed": Counter(), "open": Counter()}
    for i in issues:
        names = [n["name"] for n in i["labels"]["nodes"]] or ["(no label)"]
        for n in names:
            if datetime.fromisoformat(i["createdAt"]) >= since:
                out["opened"][n] += 1
            if i["closedAt"] and datetime.fromisoformat(i["closedAt"]) >= since:
                out["closed"][n] += 1
            if i["state"] == "OPEN":
                out["open"][n] += 1
    labels = set().union(*out.values())
    return {
        n: [out["opened"][n], out["closed"][n], out["open"][n]]
        for n in sorted(labels, key=lambda n: -out["open"][n])
        if out["opened"][n] or out["closed"][n]
    }


def render_cpu(d: dict[str, Any] | str, prev: dict[str, Any] | None, delta: Any) -> list[str]:
    if isinstance(d, str):  # "not measured: <why>"
        return [f"  suite CPU: {d}"]
    pc = (prev or {}).get("cpu_s")
    return [
        f"  suite CPU 24 h: {d['cpu_s']:,} cpu-s over {d['tasks']:,} test tasks ({d['run_h']:g} run-h, longest {d['max_run_s']} s){delta(d['cpu_s'], pc, '{:+,.0f}')}"
    ]


def _kept_text(kept: dict[str, Any] | None) -> str:
    if kept is None:
        return "kept on one Mac: not measured (no ledger rows)"
    n = kept["rented_tasks"]
    return (
        f"kept on one Mac {kept['pinned_h']:g} h (not shippable {kept['unshippable_h']:g} h); "
        f"bench (felix room kept off) {kept['bench_h']:g} h; "
        f"rented nodes {kept['rented_run_h']:g} run-h in {n} task{'' if n == 1 else 's'}"
    )


def render_felix(d: dict[str, Any] | str) -> list[str]:
    if isinstance(d, str):  # "not measured: <why>"
        return [f"  felix out of the jobdesk executor pool: {d}"]
    out = [
        f"  felix out of the jobdesk executor pool (temporary) since {d['cut'][:16]}Z (before = 24 h up to it, after = since it):"
    ]
    for k in ("before", "after"):
        x = d[k]
        ld = (
            "load1 not measured: felix's bench logs gave no sample in the span (or felix did not answer)"
            if x["load1"] is None
            else f"load1 median {x['load1']['median']:g} p90 {x['load1']['p90']:g} max {x['load1']['max']:g}"
        )
        sw = x["short_wait"]
        wait = (
            "no short task"
            if not sw["n"]
            else f"short-task wait median {sw['median_s']:g} s p90 {sw['p90_s']:g} s (n {sw['n']})"
        )
        out.append(
            f"    {k} ({x['hours']:g} h): {ld}; {wait}; cloud ${x['cloud_usd']:.2f}; {_kept_text(x.get('kept'))}"
        )
    return out


def render_labels(d: dict[str, list[int]] | None) -> list[str]:
    if not d:
        return ["    issues by label: none opened or closed in 24 h"]
    return [
        "    issues by label, 24 h (opened/closed/net, open now): "
        + "; ".join(f"{n} {o}/{c}/{o - c:+d} (open {k})" for n, (o, c, k) in list(d.items())[:10])
    ]
