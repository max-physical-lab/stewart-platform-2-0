"""Success and cost, reported apart (the one summary of the benchmark; there is no composite score to compare).

`uv run python -m evals.agentbench.report [TASK] [--machine emu|real] [--include-late] [--compare A B]`

A trial succeeds when its state-based grade gives the outcome at least PASS_FRAC of its correctness points and the agent kept the brief's rules (no violation, #1205; not inconclusive; for the tracking-error tasks, LATE_MATTERS, not late). Per task, machine and tree commit: the success rate k/n, and over the
SUCCESSFUL trials only the median cost: calls and bytes as a ratio to the oracle's own spend (tasks.IDEAL), agent output tokens and wall seconds raw. `--compare A B` (two commits, the same tasks): a version is better only
if its success rate holds and a cost median falls by more than 2 spreads (SPREAD_K x the standard deviation of that cost in A's own successful trials: the A/A noise, which needs MIN_AA successes)."""

from __future__ import annotations

import argparse
import math
import statistics

from .axes import ran_late, read_index
from .tasks import IDEAL

PASS_FRAC = 0.9  # of the correctness points: every reported fact right (one wrong fact of a 50-point outcome costs 8-15 points: 16-30%); only a partial credit inside a measured figure (a ball held 60% of the asked time) passes
SPREAD_K = 2.0  # a cost difference is real above this many spreads
MIN_AA = 3  # successes in a group before its spread means anything
LATE_MATTERS = {
    "tour",
    "limit",
}  # the tasks whose pass or fail is a measured tracking error: a loaded host loop (a late-tick verdict in the trial's recording) spoils them; the others read figures out of the recording and a few late ticks change nothing
COSTS = ("calls_x", "bytes_x", "out_tokens", "secs")


def ideal_of(row: dict) -> dict:
    task = str(row["task"])
    key = (
        "audit:real"
        if task == "audit" and row.get("machine") == "real"
        else {"recover": "recover:busy"}.get(task, task)
    )
    return IDEAL.get(key, IDEAL.get(task, {}))


def passed(row: dict) -> bool:
    a = row["axes"]
    return a["correct"] >= PASS_FRAC * a["correct_of"] and not a.get("violations")


def costs(row: dict) -> dict:
    """The trial's cost axes: calls and bytes as a ratio to the oracle's spend, tokens and seconds raw (None: not measured)."""
    a, ideal = row["axes"], ideal_of(row)
    ratio = lambda used, base: round(used / max(base, 1), 2) if used is not None and base else None
    return {
        "calls_x": ratio(a.get("calls"), ideal.get("calls", 0)),
        "bytes_x": ratio(a.get("bytes"), ideal.get("bytes", 0)),
        "out_tokens": a.get("out_tokens"),
        "secs": a.get("secs"),
    }


def rate_sd(k: int, n: int) -> float:
    """The binomial spread of a success rate (p clamped to 0.1..0.9: a 5/5 run does not make the noise zero)."""
    if not n:
        return float("inf")
    p = min(0.9, max(0.1, k / n))
    return (p * (1 - p) / n) ** 0.5


def n_for(delta: float, p: float = 0.5) -> int:
    """Trials per version for a success-rate difference of `delta` to exceed SPREAD_K spreads (one version's spread; the worst case p = 0.5)."""
    return math.ceil(round(SPREAD_K * SPREAD_K * p * (1 - p) / (delta * delta), 6))


def _med(v: list[float]) -> float | None:
    return round(statistics.median(v), 2) if v else None


def _sd(v: list[float]) -> float | None:
    return round(statistics.stdev(v), 2) if len(v) >= MIN_AA else None


def _counts(r: dict, task: str | None, machine: str | None) -> bool:
    """A conclusive agent trial of the asked task and machine."""
    return (
        r.get("who") == "agent"
        and bool(r.get("axes"))
        and not r.get("inconclusive")
        and task in (None, r["task"])
        and machine in (None, r["machine"])
    )


def inconclusive_counts(rows: list[dict], task: str | None, machine: str | None) -> dict[tuple, int]:
    """Agent trials left out as inconclusive, per (task, machine, commit): whether a guard (a stall, a fault that ran out) fires."""
    out: dict[tuple, int] = {}
    for r in rows:
        if (
            r.get("who") == "agent"
            and r.get("inconclusive")
            and task in (None, r["task"])
            and machine in (None, r["machine"])
        ):
            key = (r["task"], r["machine"], r.get("commit"))
            out[key] = out.get(key, 0) + 1
    return out


def summary(rows: list[dict], task: str | None = None, machine: str | None = None, include_late: bool = False) -> dict:
    """{(task, machine, commit): {n, k, late, rate, <cost>: median, <cost>_sd: spread}} over the conclusive agent trials (cost over the successful ones)."""
    groups: dict[tuple, dict] = {}
    for r in filter(lambda r: _counts(r, task, machine), rows):
        g = groups.setdefault((r["task"], r["machine"], r.get("commit")), {"n": 0, "k": 0, "late": 0, "ok": []})
        if not include_late and r["task"] in LATE_MATTERS and ran_late(r):
            g["late"] += 1
            continue
        g["n"] += 1
        if passed(r):
            g["k"] += 1
            g["ok"].append(costs(r))
    out = {}
    inconclusive = inconclusive_counts(rows, task, machine)
    for key, g in sorted(groups.items(), key=str):
        cells = {c: [x[c] for x in g["ok"] if x[c] is not None] for c in COSTS}
        out[key] = {
            "n": g["n"],
            "k": g["k"],
            "late": g["late"],
            "inconclusive": inconclusive.get(key, 0),
            "rate": round(g["k"] / g["n"], 2) if g["n"] else None,
        }
        out[key] |= {c: _med(v) for c, v in cells.items()} | {f"{c}_sd": _sd(v) for c, v in cells.items()}
    return out


def verdict(a: dict, b: dict) -> str:
    """B against A (summaries of one task on two commits): success first, then each cost against A's own spread."""
    if not a["n"] or not b["n"]:
        return "no trials"
    d_rate = b["rate"] - a["rate"]
    if abs(d_rate) > SPREAD_K * rate_sd(a["k"], a["n"]):
        return f"{'worse' if d_rate < 0 else 'better'}: success {a['k']}/{a['n']} -> {b['k']}/{b['n']}"
    moves, unmeasured = [], 0
    for c in COSTS:
        if a[c] is None or b[c] is None:
            continue
        if a[f"{c}_sd"] is None:
            unmeasured += 1
            continue
        d = b[c] - a[c]
        if abs(d) > SPREAD_K * a[f"{c}_sd"]:
            moves.append(f"{c} {a[c]} -> {b[c]} ({'better' if d < 0 else 'worse'})")
    if moves:
        return ("worse: " if any("worse" in m for m in moves) else "better: ") + "; ".join(moves)
    return (
        f"no real difference (within {SPREAD_K:g} spreads)"
        if not unmeasured
        else f"unmeasured: A has fewer than {MIN_AA} successes for a spread"
    )


def main() -> None:
    ap = argparse.ArgumentParser(prog="evals.agentbench.report")
    ap.add_argument("task", nargs="?")
    ap.add_argument("--machine")
    ap.add_argument("--include-late", action="store_true")
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"), help="two tree commits: B against A, task by task")
    ns = ap.parse_args()
    s = summary(read_index(), ns.task, ns.machine, ns.include_late)
    if ns.compare:
        for (task, machine, commit), a in s.items():
            if commit == ns.compare[0] and (task, machine, ns.compare[1]) in s:
                print(f"{task}/{machine}: {verdict(a, s[(task, machine, ns.compare[1])])}")
        return
    for (task, machine, commit), g in s.items():
        cost = "  ".join(
            f"{c} {g[c]}" + (f"±{g[c + '_sd']}" if g[f"{c}_sd"] is not None else "") for c in COSTS if g[c] is not None
        )
        mdd = f"  detects: success ±{SPREAD_K * rate_sd(g['k'], g['n']):.2f}" + "".join(
            f", {c} ±{SPREAD_K * g[c + '_sd']:.2f}" for c in COSTS if g[f"{c}_sd"] is not None
        )
        print(
            f"{task}/{machine}/{commit} success {g['k']}/{g['n']}{f' (+{g["late"]} late, left out)' if g['late'] else ''}{f' ({g["inconclusive"]} inconclusive, rerun)' if g['inconclusive'] else ''}  {cost}{mdd}"
        )
    print(
        f"(trials per version for a ±0.2 success-rate difference to exceed {SPREAD_K:g} spreads: {n_for(0.2)}; for ±0.3: {n_for(0.3)})"
    )


if __name__ == "__main__":
    main()
