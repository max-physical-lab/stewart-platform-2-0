"""The daily report's numbers that read the scheduler's own records (tools/dailyreport.py): what the test suite cost in CPU-seconds, when the
Mac-only tests last had a verdict, and the issues' net change per label. One source each: the jobdesk ledger (`~/.local/state/jobdesk/ledger.jsonl`;
felix's own for the runs submitted there, read over ssh) and the issues swept by number (tools/debtreport.py)."""

from __future__ import annotations

import json
import subprocess
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from core import paths


CI_MAC = "ci-mac"  # the Mac-only tests (.jobdesk.toml [task.ci-mac]); a ledger row's why is the task name, then " — <why>" when one was given
MAC_DUE_H = 30.0  # one nightly a day (.github/workflows/tests.yml `mac`) plus the 6 h it may wait in felix's queue (its timeout-minutes 360)
HOUR = 3600


def _state() -> Path:
    from tools.dailyreport import jobdesk_dir  # one definition of where the jobdesk state is

    return jobdesk_dir()


def ledger() -> list[dict[str, Any]]:
    try:
        rows = [json.loads(line) for line in (_state() / "ledger.jsonl").read_text().splitlines() if line.strip()]
    except (OSError, ValueError):
        return []
    return [r for r in rows if {"at", "run_s"} <= r.keys()]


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


def felix_ci_mac() -> list[dict[str, Any]] | None:
    """The ci-mac rows of felix's jobdesk ledger (the nightly submits there), read over ssh; None when felix cannot be read."""
    script = f'grep -F \'"why": "{CI_MAC}\' ~/.local/state/jobdesk/ledger.jsonl | tail -n 50'
    try:
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", paths.ssh("felix"), script],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode not in (0, 1):  # grep's 1: no such row
        return None
    rows = []
    for line in proc.stdout.splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def _ci_mac(rows: list[dict[str, Any]], ledger_of: str) -> list[dict[str, Any]]:
    return [
        {"at": float(r["at"]), "rc": r.get("rc"), "where": r.get("where"), "token": r.get("token"), "ledger": ledger_of}
        for r in rows
        if str(r.get("why", "")).split(" — ")[0] == CI_MAC and "at" in r
    ]


def mac_only(now: float, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The newest run of the Mac-only tests in either Mac's jobdesk ledger (the nightly on felix, a cover from oscar) and its age: a run is a
    pytest verdict, its rc 0 passed; no run within MAC_DUE_H is missing coverage. `felix_read` False: felix's ledger was not read."""
    there = felix_ci_mac()
    runs = sorted(
        _ci_mac(ledger() if rows is None else rows, "oscar") + _ci_mac(there or [], "felix"), key=lambda r: r["at"]
    )
    last = runs[-1] if runs else None
    return {
        "last": last,
        "age_h": None if last is None else round((now - last["at"]) / HOUR, 1),
        "felix_read": there is not None,
        "due_h": MAC_DUE_H,
    }


def _mac_judged(d: dict[str, Any]) -> bool:
    """A verdict within the due time, in either ledger."""
    return d["age_h"] is not None and d["age_h"] <= d["due_h"]


def _mac_missing(d: dict[str, Any]) -> bool:
    """No verdict within the due time, measured: both ledgers were read (felix's unread could hold the night's run)."""
    return d["felix_read"] and not _mac_judged(d)


def mac_finding(d: dict[str, Any] | str) -> list[str]:
    """The finding the report puts first when the Mac-only tests have had no verdict for over a day: missing coverage, not a failed test."""
    if isinstance(d, str) or not _mac_missing(d):
        return []
    last = d["last"]
    since = (
        "in either jobdesk ledger"
        if last is None
        else f"for {d['age_h']:g} h (last {datetime.fromtimestamp(last['at']).strftime('%Y-%m-%d %H:%M')} on {last['where']}, rc {last['rc']})"
    )
    return [
        f"!! FINDING: the Mac-only tests (jobdesk {CI_MAC}) have no verdict {since}: missing coverage, not a failed test. The nightly "
        "(tests.yml `mac`) was refused before pytest (felix out of the executor pool, or no products verified fresh for the commit: its "
        f"run's error says which). Cover main from an oscar checkout: `npm run bootstrap`, then `jobdesk {CI_MAC}`"
    ]


def render_mac(d: dict[str, Any] | str) -> list[str]:
    head = f"  Mac-only tests (jobdesk {CI_MAC}, nightly on felix): "
    if isinstance(d, str):  # "not measured: <why>"
        return [head + d]
    last = d["last"]
    if not d["felix_read"] and not _mac_judged(d):
        return [
            head + f"not measured: felix's jobdesk ledger was not read, and oscar's has no run within {d['due_h']:g} h"
        ]
    if last is None:
        return [head + "no run in either jobdesk ledger: missing coverage"]
    verdict = (
        "passed"
        if last["rc"] == 0
        else f"rc {last['rc']}: tests failed (jobdesk output {last['token']} on {last['ledger']})"
    )
    gap = f"; no verdict for over {d['due_h']:g} h: missing coverage" if _mac_missing(d) else ""
    return [head + f"last judged {d['age_h']:g} h ago on {last['where']}, {verdict}{gap}"]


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


def render_labels(d: dict[str, list[int]] | None) -> list[str]:
    if not d:
        return ["    issues by label: none opened or closed in 24 h"]
    return [
        "    issues by label, 24 h (opened/closed/net, open now): "
        + "; ".join(f"{n} {o}/{c}/{o - c:+d} (open {k})" for n, (o, c, k) in list(d.items())[:10])
    ]
