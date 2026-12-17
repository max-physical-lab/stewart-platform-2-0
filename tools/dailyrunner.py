"""Line 5a of the daily report (Boss, 12-17): the runner each hub actually runs, read from felix's process table. `rtcore` means an sp2-daemon
child of the hub process, with its cache key; `python` means no such child. Until #1285 closes, a hub that is not rtcore is a finding; after it
closes, any hub that is not rtcore is an alarm. The key is shown, not compared with the deployed sha: that mapping needs the deploy record."""

from __future__ import annotations

import re
import subprocess
from typing import Any

from core import paths

HUBS = {"SIM": 8730, "REAL": 8731}  # deploy/ops.json: felix's SIM and REAL hubs
DAEMON_KEY = re.compile(r"sp2-daemon-([0-9a-f]{12})")
PS = "ps -axo pid=,ppid=,command="
TRACKED_ISSUE = 1285  # deploys fall back to Python with no cached daemon; closing it makes any non-rtcore hub an alarm


def parse(text: str) -> list[tuple[int, int, str]]:
    """(pid, ppid, command) of each row of `ps -axo pid=,ppid=,command=`."""
    rows = []
    for line in text.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            rows.append((int(parts[0]), int(parts[1]), parts[2]))
    return rows


def runner(rows: list[tuple[int, int, str]], port: int) -> dict[str, Any]:
    """The runner of the hub that listens on `port`: rtcore (the daemon's cache key) or python; `not running` when no hub process has the port."""
    hubs = [pid for pid, _, cmd in rows if "host.server" in cmd.split() and str(port) in cmd.split()]
    if not hubs:
        return {"runner": "not running", "key": None, "pid": None}
    kids: dict[int, list[tuple[int, str]]] = {}
    for pid, ppid, cmd in rows:
        kids.setdefault(ppid, []).append((pid, cmd))
    seen: set[int] = set()
    stack = list(hubs)
    while stack:
        for pid, cmd in kids.get(stack.pop(), []):
            if pid in seen:
                continue
            seen.add(pid)
            stack.append(pid)
            if m := DAEMON_KEY.search(cmd):
                return {"runner": "rtcore", "key": m.group(1), "pid": pid}
    return {"runner": "python", "key": None, "pid": hubs[0]}


def read_felix() -> list[tuple[int, int, str]]:
    """felix's process table over ssh (BatchMode: a password prompt is a failure, not a hang). OSError when felix does not answer."""
    proc = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", paths.ssh("felix"), PS],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise OSError(f"felix did not answer ps over ssh: {proc.stderr.strip()[-200:]}")
    return parse(proc.stdout)


def issue_closed(swept: Any) -> bool | None:
    """Whether #1285 is closed in the sweep (debtreport.sweep: one dict per issue); None when the sweep or the issue is missing from it."""
    if not isinstance(swept, list):
        return None
    for issue in swept:
        if issue.get("number") == TRACKED_ISSUE:
            return issue.get("state") == "CLOSED"
    return None


def check(swept: Any) -> dict[str, Any]:
    """Each hub's runner from felix's process table, and whether #1285 is closed in the sweep."""
    rows = read_felix()
    return {"hubs": {name: runner(rows, port) for name, port in HUBS.items()}, "issue_1285_closed": issue_closed(swept)}


def _not_rtcore(d: dict[str, Any]) -> list[tuple[str, str]]:
    """(hub, its runner) of each hub that is not rtcore."""
    return [(name, h["runner"]) for name, h in d["hubs"].items() if h["runner"] != "rtcore"]


def line(d: dict[str, Any] | str) -> list[str]:
    """A: each hub's runner, with the daemon's cache key when there is one."""
    if isinstance(d, str):
        return [f"A Runner per hub: {d}"]
    parts = []
    for name, h in d["hubs"].items():
        key = f" sp2-daemon-{h['key']}" if h["key"] else ""
        parts.append(f"{name} {h['runner']}{key}")
    return [f"A Runner per hub (felix ps): {'; '.join(parts)}"]


def findings(d: dict[str, Any] | str) -> list[str]:
    """A finding for each hub that is not rtcore while #1285 is open; an alarm once it is closed. An unknown #1285 state is a finding.
    A measurement that did not happen is not a mismatch: its line says not measured."""
    if isinstance(d, str):
        return []
    bad = _not_rtcore(d)
    if not bad:
        return []
    closed = d["issue_1285_closed"]
    tag = "!! ALARM" if closed else "!! FINDING"
    why = (
        "#1285 is closed"
        if closed
        else "until #1285 lands: deploys fall back to Python when no daemon is cached"
        if closed is False
        else "#1285 state not measured, so this is a finding"
    )
    return [f"{tag}: {name} runs the {runner_name} runner, not rtcore ({why})" for name, runner_name in bad]
