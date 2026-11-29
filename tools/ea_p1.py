"""EA-P1: the exit gate of P1 as one table (docs/unify-plan 09 A4, 04 §4 items 3–4, §9 E3).

Pure rules here: the items, the nearest-rank p99, the table, the verdict, and the runbook (04 P1.10 steps 9–12) over any
client with the host.client methods. tools/ea_p1_run.py is the felix side (scratch emu hubs, the real Client, the loop's
window); `sh tools/ea-p1.sh` runs it through tools/run.sh and prints this table. Exit 0 only when every required row passes:
a row that did not run is a failure, not a skip.

Rows (each has a limit; the run's numbers are printed beside it):
  E3.<rig>.<k>       the runbook runs to its end with no refusal, k = 1..RUNS in a row, for each rig (09 A4 EA-P1-soak)
  TAKEOVER.<rig>     a holder whose tab went quiet is taken over within TAKEOVER_S of its last command (09 E3 (2))
  LOOP.crank-level   the legs loop over LOOP_S: p99 period <= P99_MS, overruns <= OVERRUN_PCT (04 §4.4; looptime.OVERRUN)
Not here yet: 09 A4's frame-build p99 (`sh tools/rtf.sh`), which the coordinator's definition of EA-P1 leaves out.
"""

from __future__ import annotations

import json
import math
import sys
from collections.abc import Callable
from dataclasses import dataclass

P99_MS = 7.5  # the legs loop's period, 99th percentile (04 §4.4)
OVERRUN_PCT = 1.0  # % of the loops in the window that overran (a period > 1.5 / 200 s)
TAKEOVER_S = 6.0  # the agent's claim succeeds this soon after the holder's tab went quiet (09 E3 (2))
ENABLE_S = 6.0  # the machine is on this soon after enable (ENABLE_TIMEOUT, 04 P1.10 step 9)
LOOP_S = 60.0
RUNS = 3  # the runbook, three times in a row, per rig
RIGS = ("platform", "crank-level")
EXPECTED_REFUSALS: frozenset[str] = frozenset()  # the runbook names a refusal it expects here; none so far (09 E3: no refusals)


def p99(xs: list[float]) -> float | None:
    """Nearest-rank 99th percentile: the value at rank ceil(0.99 n); None without a sample."""
    if not xs:
        return None
    s = sorted(xs)
    return s[max(0, math.ceil(0.99 * len(s)) - 1)]


@dataclass(frozen=True)
class Row:
    item: str
    ok: bool
    value: str  # what was measured (or what happened)
    limit: str
    note: str = ""


def required(rigs=RIGS) -> list[str]:
    """Every row the gate needs: the runbook k times per rig, the takeover per rig, the loop of the crank-level rig."""
    out = [f"E3.{rig}.{k}" for rig in rigs for k in range(1, RUNS + 1)]
    return out + [f"TAKEOVER.{rig}" for rig in rigs] + ["LOOP.crank-level"]


def run_row(rig: str, k: int, steps: list[dict]) -> Row:
    """One runbook run: passes when every step ran and none was refused (but EXPECTED_REFUSALS)."""
    bad = [s for s in steps if not s["ok"] and s["error"].split(":")[0] not in EXPECTED_REFUSALS]
    secs = sum(s.get("s", 0.0) for s in steps)
    if not steps:
        return Row(f"E3.{rig}.{k}", False, "no steps", "runbook to its end", "the runbook did not start")
    if bad:
        first = bad[0]
        return Row(f"E3.{rig}.{k}", False, f"stopped at {first['name']}", "runbook to its end, no refusal", first["error"])
    return Row(f"E3.{rig}.{k}", True, f"{len(steps)} steps, {secs:.1f} s", "runbook to its end, no refusal")


def takeover_row(rig: str, seconds: float | None, error: str = "") -> Row:
    if seconds is None:
        return Row(f"TAKEOVER.{rig}", False, "not taken over", f"<= {TAKEOVER_S:g} s", error or "the claim never succeeded")
    return Row(f"TAKEOVER.{rig}", seconds <= TAKEOVER_S, f"{seconds:.2f} s", f"<= {TAKEOVER_S:g} s")


def loop_row(window: dict | None) -> Row:
    """The crank-level loop's window: {"p99_ms", "overruns", "loops", ...} (the samples' p99 is the rule's, not the loop's)."""
    limit = f"p99 <= {P99_MS:g} ms, overruns <= {OVERRUN_PCT:g} %"
    if not window or window.get("loops", 0) == 0:
        return Row("LOOP.crank-level", False, "no loops", limit, "the loop did not run in the window")
    if window.get("p99_ms") is None:
        return Row("LOOP.crank-level", False, "no p99", limit,
                   "the window carries no p99_ms: LoopStats keeps no period samples (host/crankrig/looptime.py, P1.7)")
    pct = 100.0 * window["overruns"] / window["loops"]
    ok = window["p99_ms"] <= P99_MS and pct <= OVERRUN_PCT
    return Row("LOOP.crank-level", ok, f"p99 {window['p99_ms']:.2f} ms, overruns {pct:.2f} % of {window['loops']}", limit)


def runbook(client, rig: str, move: Callable, fresh: Callable, clock: Callable[[], float]) -> list[dict]:
    """04 P1.10 steps 9–12 as an agent runs them: enable (on within ENABLE_S), release (off), enable again, the first move,
    then the same move from a fresh client (step 12). `move(client)` is the rig's move; `fresh()` a new client. Never raises:
    the first failing step is the last one, and it says why."""
    steps: list[dict] = []

    def step(name: str, fn: Callable[[], None]) -> bool:
        t = clock()
        try:
            fn()
        except Exception as e:  # noqa: BLE001 — a refusal, a timeout or a broken reply: named, and the run stops there
            steps.append({"name": name, "ok": False, "s": clock() - t, "error": f"{type(e).__name__}: {e}"})
            return False
        steps.append({"name": name, "ok": True, "s": clock() - t, "error": ""})
        return True

    def need(ok: bool, what: str) -> None:
        if not ok:
            raise RuntimeError(what)

    def enable() -> None:
        client.power("enable")
        need(client.wait("on", ENABLE_S), f"not on within {ENABLE_S:g} s")

    def release() -> None:
        client.power("release")
        need(client.wait("off", ENABLE_S), f"not off within {ENABLE_S:g} s")

    steps_plan = [("claim", client.claim), ("enable", enable), ("release", release), ("enable again", enable),
                  ("move", lambda: move(client))]
    for name, fn in steps_plan:
        if not step(name, fn):
            return steps
    try:
        other = fresh()
    except Exception as e:  # noqa: BLE001 — step 12 cannot connect: a failing step, the same as any other
        steps.append({"name": "move (fresh client)", "ok": False, "s": 0.0, "error": f"{type(e).__name__}: {e}"})
        return steps
    step("move (fresh client)", lambda: move(other))
    return steps


def table(rows: list[Row]) -> str:
    cols = ("", "item", "value", "limit")
    lines = [" | ".join(cols), " | ".join("-" * len(c) for c in cols)]
    for r in rows:
        lines.append(" | ".join(("PASS" if r.ok else "FAIL", r.item, r.value, r.limit)))
        if r.note and not r.ok:
            lines.append(f"        note: {r.note}")
    return "\n".join(lines)


def verdict(rows: list[Row], rigs=RIGS) -> tuple[int, list[Row]]:
    """(exit code, the full table): every required row must be present and pass; a missing one is a failing row."""
    by = {r.item: r for r in rows}
    full = [by.get(name) or Row(name, False, "not run", "present and passing", "the gate did not produce this row")
            for name in required(rigs)]
    full += [r for r in rows if r.item not in required(rigs)]  # extra rows are shown and judged too
    return (0 if all(r.ok for r in full) else 1), full


def main() -> int:
    """`python -m tools.ea_p1 < rows.json`: the felix side's rows, printed as the table; the exit code is the verdict's."""
    data = json.loads(sys.stdin.read())
    rows = [Row(**r) for r in data["rows"]]
    code, full = verdict(rows)
    print(table(full))
    print(f"EA-P1: {'PASS' if code == 0 else 'FAIL'} ({sum(r.ok for r in full)}/{len(full)} rows)")
    return code


if __name__ == "__main__":
    sys.exit(main())
