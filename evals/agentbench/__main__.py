"""Put a fresh operator on the machine, once a case or more, and see whether he gets there and what stood in his way.

uv run python -m evals.agentbench                         every case on emulated machines of its own
uv run python -m evals.agentbench held stop --times 3     two of them, three operators each
uv run python -m evals.agentbench balance --hub real      on a hub that is up: it moves, and is left as the last operator left it"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from typing import Any

from core import paths

from .cases import CASES, SCRIPT
from .hub import Hub, HubAt, free_port
from .operate import EMULATED, REAL, work

ANYWHERE = [name for name, case in CASES.items() if not case.planted]


def trial(name: str, n: int, hub: HubAt, model: str) -> dict[str, Any]:
    """One operator on `hub`, put in the case's state; `short`: what is missing of the goal ("": reached)."""
    case = CASES[name]
    goal = case.setup(hub)
    if not case.missing(hub, goal):
        raise RuntimeError("the goal was reached before anybody worked")
    did = work(hub.url, case.told.format(**goal), EMULATED if isinstance(hub, Hub) else REAL, model)
    return {"case": name, "n": n, "goal": goal, "short": case.missing(hub, goal), **did}


def one(name: str, n: int, a: argparse.Namespace) -> dict[str, Any]:
    try:
        if a.hub:
            hub = HubAt(a.hub)
            try:
                return trial(name, n, hub, a.model)
            finally:
                hub.close()
                hub.cli("routines", "delete", SCRIPT)
        with Hub(free_port(), extra=("--truth-ball", f"rand:{n}"), keep=a.out / f"{name}-{n}") as own:
            return trial(name, n, own, a.model)
    except (RuntimeError, OSError) as e:  # the machine or the operator did not come about: no verdict on the interface
        return {"case": name, "n": n, "error": str(e)}


def told(rows: list[dict[str, Any]]) -> str:
    """A line a case (the figures: the median operator's), then each operator's own account."""
    out = [f"{'case':9}{'reached':>8}{'calls':>7}{'failed':>8}{'read':>9}{'written':>9}{'took':>7}"]
    for name in dict.fromkeys(r["case"] for r in rows):
        ran = [r for r in rows if r["case"] == name and "error" not in r]
        if ran:
            calls, failed, read, tokens, secs = (
                median(r[k] for r in ran) for k in ("calls", "failed", "bytes", "tokens", "secs")
            )
            got = f"{sum(not r['short'] for r in ran)}/{len(ran)}"
            out.append(f"{name:9}{got:>8}{calls:7.0f}{failed:8.0f}{read / 1000:6.1f} kB{tokens:5.0f} tok{secs:5.0f} s")
    for r in rows:
        how = f"no trial: {r['error']}" if "error" in r else r["short"] or "reached"
        out.append(f"\n== {r['case']} {r['n']}: {how}\n{r.get('account', '')}")
    return "\n".join(out)


def asked() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="evals.agentbench", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("cases", nargs="*", metavar="CASE", help=f"of {', '.join(CASES)}")
    ap.add_argument("--times", type=int, default=1, help="operators a case")
    ap.add_argument("--at-once", type=int, default=2, help="emulated machines at a time (2 cores each)")
    ap.add_argument("--hub", help="a hub that is up already, as host.client takes it")
    ap.add_argument("--model", default="claude-opus-5-6")
    ap.add_argument("--out", type=Path, help="a new folder for the records")
    a = ap.parse_args()
    a.cases = a.cases or (ANYWHERE if a.hub else list(CASES))
    if unknown := set(a.cases) - set(CASES):
        ap.error(f"no case {', '.join(sorted(unknown))}; there are {', '.join(CASES)}")
    if a.hub and (planted := [n for n in a.cases if n not in ANYWHERE]):
        ap.error(
            f"{', '.join(planted)}: only on an emulated machine started here (no --hub); on {a.hub}: {', '.join(ANYWHERE)}"
        )
    a.out = a.out or paths.out_dir("agentbench", time.strftime("%Y%m%d-%H%M%S"))
    return a


def main() -> int:
    a = asked()
    a.out.mkdir(parents=True)
    with ThreadPoolExecutor(1 if a.hub else a.at_once) as pool:
        jobs = [(name, n) for n in range(a.times) for name in a.cases]
        rows = list(pool.map(lambda job: one(job[0], job[1], a), jobs))
    (a.out / "trials.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(told(rows), f"\n\nrecords: {a.out}")
    return 0 if all(r.get("short") == "" for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
