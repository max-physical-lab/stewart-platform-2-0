"""Whether the simulated board (the G474's firmware) stopped the plate in a run, when, and why, against when the ball first touched the edge (s of the run).

    uv run python review-scripts/trips.py '{"rt": "engine", "hz": 120, "way": "line", "strict": 10}' SHOVE first:n [first:n ...]"""

import json
import sys

import rvbench as B
from core import procpool


def watch(job: dict) -> list:
    """The chain of `job` with the board's fault read every tick: [(s of the plant, what)] from the run's start on, and its moves."""
    seen: list = []
    own = B.setup

    def setup(*a, **k):
        trial, law, p = own(*a, **k)
        seen.append((p.t, ""))
        trial.runner.on_tick.append(lambda _: seen.append((round(p.t, 3), s)) if (s := said(trial)) and seen[-1][1] != s else None)
        return trial, law, p

    B.setup = setup
    try:
        out = B.chain(job)
    finally:
        B.setup = own
    return [seen, out["moves"]]


def said(trial) -> str:
    st = trial.machine.status()
    return "" if st.fault is None and trial.machine.lost is None else f"{st.fault} {trial.machine.lost}"


if __name__ == "__main__":
    v, shove = json.loads(sys.argv[1]), float(sys.argv[2])
    jobs = [{"v": v, "seed": int(f) // 8, "first": int(f), "n": int(n), "shove": shove} for f, n in (x.split(":") for x in sys.argv[3:])]
    with procpool.pool(4) as ex:
        for j, (seen, moves) in zip(jobs, ex.map(watch, jobs), strict=True):
            t0 = seen.pop(0)[0]
            stop = round(seen[0][0] - t0, 2) if seen else None
            fair = [m for m in B.fair_starts(moves) if stop is None or m["T"] < stop]  # (the move it stopped in counts as stopped, not as a contact, where the stop came first)
            hit = {m["i"]: round(m["T"] + m["t_contact"], 2) for m in fair if m["contact"]}
            print(f"run from move {j['first']}: board stopped at {stop} s {seen[0][1] if seen else ''}; moves begun before it {len(fair)}; touched at {hit}", flush=True)
