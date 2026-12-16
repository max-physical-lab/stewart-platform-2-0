"""Two versions (or one version run twice) compared on the same seeds, seed by seed (the paired difference), next to the unpaired spread.

`uv run python -m evals.agentbench.paired TASK A B [--machine emu]`   A, B: tree commits; A = B pairs each seed's first run with its second (the A/A: how much one seed's cost moves between two runs of one version).

Per cost (calls x oracle, bytes x oracle, output tokens): the median per-seed difference B - A and the paired minimum detectable difference, SPREAD_K x the standard deviation of those per-seed differences; next to it the unpaired one (SPREAD_K x the spread of A's costs over its seeds). Success: the seeds where only A or only B passed.
Seconds are bimodal (a run that stops the script against one that waits it out): their medians are shown with the share of runs that stopped the script, and no spread."""

from __future__ import annotations

import argparse
import statistics

from .axes import ran_late, read_index
from .report import COSTS, LATE_MATTERS, SPREAD_K, costs, passed
from .rules import runs_verb
from .usage import measure

SPREAD_COSTS = tuple(c for c in COSTS if c != "secs")


def stopped_script(row: dict) -> bool:
    """The agent ended the running script itself (`stop-script`) instead of waiting for it (None: no transcript kept)."""
    try:
        return any(runs_verb(c, "stop-script") for c in measure(row["transcript"])["commands"])
    except (KeyError, OSError, TypeError):
        return False


def by_seed(rows: list[dict], task: str, machine: str, commit: str) -> dict[int, list[dict]]:
    """{seed: its conclusive agent runs on `commit`, oldest first} (a tracking-error task's late run does not count)."""
    out: dict[int, list[dict]] = {}
    for r in sorted(rows, key=lambda r: r.get("at", 0)):
        if (
            (r.get("who"), r.get("task"), r.get("machine"), r.get("commit")) != ("agent", task, machine, commit)
            or r.get("inconclusive")
            or not r.get("axes")
        ):
            continue
        if task in LATE_MATTERS and ran_late(r):
            continue
        out.setdefault(r["seed"], []).append(r)
    return out


def pairs(rows: list[dict], task: str, machine: str, a: str, b: str) -> list[tuple[int, dict, dict]]:
    """[(seed, A's run, B's run)]: A against B on each seed they share; for A = B the seed's first and second run."""
    ra, rb = by_seed(rows, task, machine, a), by_seed(rows, task, machine, b)
    if a == b:
        return [(s, v[0], v[1]) for s, v in sorted(ra.items()) if len(v) >= 2]
    return [(s, ra[s][0], rb[s][0]) for s in sorted(ra) if s in rb]


def _cost_stats(both: list[tuple[dict, dict]], c: str) -> dict:
    """One cost over the seeds both versions passed: the per-seed differences, their spread and A's own spread."""
    d = [y[c] - x[c] for x, y in both if x[c] is not None and y[c] is not None]
    own = [x[c] for x, _ in both if x[c] is not None]
    sd = statistics.stdev(d) if len(d) >= 2 else None
    return {
        "k": len(d),
        "median_diff": round(statistics.median(d), 2) if d else None,
        "sd_diff": round(sd, 2) if sd is not None else None,
        "mdd": round(SPREAD_K * sd, 2) if sd is not None else None,
        "unpaired_mdd": round(SPREAD_K * statistics.stdev(own), 2) if len(own) >= 2 else None,
    }


def _side(runs: list[dict]) -> tuple[float | None, float | None]:
    """The median seconds of the passed runs and the share of runs that stopped the script."""
    secs = [r["axes"]["secs"] for r in runs if passed(r) and r["axes"].get("secs") is not None]
    return (
        round(statistics.median(secs), 1) if secs else None,
        round(sum(stopped_script(r) for r in runs) / len(runs), 2) if runs else None,
    )


def paired(rows: list[dict], task: str, machine: str, a: str, b: str) -> dict:
    """{seeds, only_a, only_b, <cost>: {k, median_diff, sd_diff, mdd, unpaired_mdd}, secs: {a, b}, stopped: {a, b}} for the seeds both versions ran."""
    ps = pairs(rows, task, machine, a, b)
    both = [(costs(x), costs(y)) for _, x, y in ps if passed(x) and passed(y)]
    out: dict = {
        "seeds": [s for s, _, _ in ps],
        "only_a": sum(passed(x) and not passed(y) for _, x, y in ps),
        "only_b": sum(passed(y) and not passed(x) for _, x, y in ps),
    }
    out |= {c: _cost_stats(both, c) for c in SPREAD_COSTS}
    sides = {"a": _side([x for _, x, _ in ps]), "b": _side([y for _, _, y in ps])}
    out["secs"] = {k: v[0] for k, v in sides.items()}
    out["stopped"] = {k: v[1] for k, v in sides.items()}
    return out


def main() -> None:
    ap = argparse.ArgumentParser(prog="evals.agentbench.paired")
    ap.add_argument("task")
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--machine", default="emu")
    ns = ap.parse_args()
    got = paired(read_index(), ns.task, ns.machine, ns.a, ns.b)
    print(
        f"{ns.task}/{ns.machine} {ns.a} -> {ns.b} on seeds {got['seeds']}: passed only in A {got['only_a']}, only in B {got['only_b']}"
    )
    for c in SPREAD_COSTS:
        g = got[c]
        print(
            f"  {c:11s} n={g['k']}  median diff {g['median_diff']}  paired detects ±{g['mdd']}  (unpaired ±{g['unpaired_mdd']})"
        )
    print(
        f"  secs        median A {got['secs']['a']} B {got['secs']['b']}; runs that stopped the script: A {got['stopped']['a']} B {got['stopped']['b']}"
    )


if __name__ == "__main__":
    main()
