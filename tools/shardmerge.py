"""Merge the shards of a sharded run (space/shard.py: `--shard i/k`) into the report the whole run writes.

    uv run python tools/shardmerge.py <dir> [<dir> …]

For each dir: the shard files of a kind there — montecarlo.<i>-of-<k>.json (balance/montecarlo.py), limits.<i>-of-<k>.json
(host/limits.py), report.<i>-of-<k>.json (host/battery.py) — all k of them, of one run (same k, same settings), refused
otherwise, are merged: the jobs in the order the whole run has them, the same summary, the same figure and Markdown.
wall_s is the slowest shard's (the run's wall time); the shard files stay.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

KINDS = ("montecarlo", "limits", "report")


def shards(d: Path, stem: str) -> list[dict]:
    """The shard files of `stem` in `d`, parsed: exactly the k of one run, in order of i; [] if there are none."""
    found = {}
    for f in d.glob(f"{stem}.*-of-*.json"):
        m = re.fullmatch(rf"{stem}\.(\d+)-of-(\d+)\.json", f.name)
        if m:
            found[(int(m[1]), int(m[2]))] = json.loads(f.read_text())
    if not found:
        return []
    ks = {k for _, k in found}
    if len(ks) != 1:
        raise SystemExit(f"{d}/{stem}: shards of different runs (k = {sorted(ks)})")
    k = ks.pop()
    if missing := [i for i in range(k) if (i, k) not in found]:
        raise SystemExit(f"{d}/{stem}: shard(s) {missing} of {k} are missing")
    out = [found[(i, k)] for i in range(k)]
    first = {x: v for x, v in out[0].items() if x not in ("trials", "ladders", "rest", "frf", "summary", "wall_s", "shard")}
    for i, r in enumerate(out):
        if {x: v for x, v in r.items() if x not in ("trials", "ladders", "rest", "frf", "summary", "wall_s", "shard")} != first:
            raise SystemExit(f"{d}/{stem}: shard {i} was run with other settings than shard 0")
    return out


def montecarlo(d: Path, parts: list[dict]) -> None:
    from balance.montecarlo import result  # noqa: PLC0415
    from balance.plots import montecarlo_figure  # noqa: PLC0415
    trials = sorted((t for p in parts for t in p["trials"]), key=lambda t: t["i"])
    n = parts[0]["n"]
    if [t["i"] for t in trials] != list(range(n)):
        raise SystemExit(f"{d}/montecarlo: {len(trials)} trials for n = {n}: not the whole run")
    res = result(n, parts[0]["seed"], parts[0]["ctl"], parts[0]["kf"], trials, parts[0].get("belief", "command"), parts[0].get("opts"))
    (d / "montecarlo.json").write_text(json.dumps(res))
    montecarlo_figure(res, d)


def limits(d: Path, parts: list[dict]) -> None:
    from host.limits import BALL, DIRS, PLATE  # noqa: PLC0415
    from host.limits_report import markdown  # noqa: PLC0415
    names = [*BALL, *PLATE]
    ladders = sorted((r for p in parts for r in p["ladders"]), key=lambda r: (names.index(r["name"]), list(DIRS).index(r["dir"]), r["seed"]))
    rest = sorted((r for p in parts for r in p["rest"]), key=lambda r: r["seed"])
    rep = {**{x: parts[0][x] for x in ("ctl", "kf", "seeds")}, "ball": parts[0].get("ball", "golf"), "ladders": ladders, "rest": rest,
           "wall_s": max(p["wall_s"] for p in parts)}
    (d / "limits.json").write_text(json.dumps(rep, indent=1))
    (d / "limits.md").write_text(markdown(rep))


def report(d: Path, parts: list[dict]) -> None:
    from host import frf  # noqa: PLC0415
    from host.battery import LADDERS  # noqa: PLC0415
    from host.battery_report import markdown  # noqa: PLC0415
    modes, names = parts[0]["modes"], list(LADDERS)
    ladders = sorted((r for p in parts for r in p["ladders"]), key=lambda r: (modes.index(r["mode"]), names.index(r["name"])))
    frs = [f for p in parts for f in p["frf"]]
    rep = {"seed": parts[0]["seed"], "modes": modes, "ladders": ladders, "frf": frs, "wall_s": max(p["wall_s"] for p in parts)}
    (d / "report.json").write_text(json.dumps(rep, indent=1))
    (d / "report.md").write_text(markdown(rep))
    if frs:
        frf.plot(frs, d / "bode.png")


def main() -> None:
    dirs = [Path(a) for a in sys.argv[1:]]
    if not dirs or any(a.startswith("-") for a in sys.argv[1:]):
        raise SystemExit(__doc__)
    done = 0
    for d in dirs:
        for stem, fn in zip(KINDS, (montecarlo, limits, report)):
            if parts := shards(d, stem):
                fn(d, parts)
                print(f"{d}/{stem}: {len(parts)} shards merged")
                done += 1
    if not done:
        raise SystemExit(f"no shard files in {', '.join(map(str, dirs))}")


if __name__ == "__main__":
    main()
