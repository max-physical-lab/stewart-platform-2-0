"""Smallest collision-free β per (e, r) (design/threshold.mjs): the plate pair
angle below which the platform's own parts (legs of a pair, mounts, plate)
touch somewhere it can reach. Starts from the home-pose threshold (study
--home-only results) and bisects β to `res` degrees with full-ray coverage
(design.study), all (e, r) pairs of a round in parallel. Every evaluated
design is kept in design/out/<out>.jsonl. A design whose legs cannot close
at home counts as not collision-free; a failed design stops the search.

    uv run python -m design.threshold home_scan.json [--e 5:20:5] [--r 90:160:10]
        [--res 0.5] [--workers 9] [--out threshold] [--reuse a.jsonl,…]

--e: total crank extensions (default the built one); --e, --r: `v`,
`v0:v1:dv` or `a,b,c`. Files (home scan, --reuse) are in design/out. This
run rewrites <out>.jsonl, <out>_round.jsonl and <out>_round.json, so
--reuse cannot name them: to resume, move them aside and pass them.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys

from space.jsjson import fixed, number, pretty, stringify

from .cli import OUT, read_results, value_range


def _key(d: dict) -> str:
    return f"{number(d['e'])}/{number(d['r'])}"


def args(argv: list) -> dict:
    from .variant import beta_max, built_extension
    a = {"e": None, "r": "90:160:10", "res": "0.5", "workers": "9", "out": "threshold", "reuse": ""}
    if not argv or argv[0].startswith("--"):
        raise ValueError("usage: threshold.py home_scan.json [flags]")
    for i in range(1, len(argv), 2):
        k = argv[i].removeprefix("--")
        if k not in a or i + 1 >= len(argv):
            raise ValueError(f"bad argument {argv[i]}")
        a[k] = argv[i + 1]
    rig = json.loads((OUT.parent.parent / "web" / "assets" / "rig.json").read_text())
    built = built_extension(rig)
    es = [built] if a["e"] is None else value_range(a["e"], "e")
    if not all(e >= built for e in es):
        raise ValueError(f"--e {a['e']}: total extensions, >= the built {number(built)} mm")
    res, workers, cap = float(a["res"]), float(a["workers"]), beta_max(rig)
    if not 0.001 <= res < cap:  # probes are keyed to 0.001° (design_key): a finer step would re-probe the same β
        raise ValueError(f"--res {a['res']}: want 0.001 <= res < {number(cap)}")
    if not (workers.is_integer() and workers >= 1):
        raise ValueError(f"--workers {a['workers']}")
    out, reuse = OUT / f"{a['out']}.jsonl", [OUT / f for f in a["reuse"].split(",") if f]
    mine = {str(OUT / f"{a['out']}{x}").lower() for x in (".jsonl", "_round.jsonl", "_round.json")}  # APFS ignores case
    clash = [str(f) for f in reuse if str(f).lower() in mine]
    if clash:
        raise ValueError(f"--reuse {','.join(clash)}: rewritten by this run, move it aside first")
    return {"home": argv[0], "es": es, "rs": value_range(a["r"], "r"), "res": res, "workers": str(int(workers)),
            "out": a["out"], "all": out, "reuse": reuse, "betaMax": cap}


def main(argv: list) -> None:
    o = args(argv)
    home = [x for x in read_results(OUT / o["home"]) if x.get("home") and not x["design"].get("baseline")]
    if any("radius" in x["design"] for x in home):
        raise ValueError(f"{o['home']}: home scan of designs with a fixed plate radius; thresholds are on the smallest disks")
    state = {}  # (e, r) -> {bad: highest β known to collide, good: lowest known clear}
    for e in o["es"]:
        for r in o["rs"]:
            v = [x for x in home if x["design"]["e"] == e and x["design"]["r"] == r]
            if not v:
                raise ValueError(f"no home scan for e={number(e)} r={number(r)}")
            hit = [x["design"]["beta"] for x in v if x["home"]["violation"]]
            state[_key({"e": e, "r": r})] = {"e": e, "r": r, "good": None, "step": 1.5,
                                             "bad": max([*hit, min(x["design"]["beta"] for x in v) - o["res"]])}
    o["all"].write_text("", encoding="utf-8")
    reuse = ",".join(str(f) for f in [*o["reuse"], o["all"]])
    for rnd in range(1, 10 ** 6):
        probes = []
        for s in state.values():
            if s["good"] is not None and s["good"] - s["bad"] <= o["res"] + 1e-9:
                continue
            top = o["betaMax"] - o["res"]  # the largest β probed
            if s["good"] is None and s["bad"] >= top - 1e-9:
                raise ValueError(f"e={number(s['e'])} r={number(s['r'])}: no collision-free β up to {number(top)}°")
            if s["good"] is None:
                beta = min(s["bad"] + s["step"], top)
            else:  # strictly inside; Math.round: half up
                beta = math.floor((s["bad"] + s["good"]) / 2 / o["res"] + 0.5) * o["res"]
                beta = min(max(beta, s["bad"] + o["res"]), s["good"] - o["res"])
            probes.append({"e": s["e"], "r": s["r"], "beta": float(fixed(beta, 3))})
        if not probes:
            break
        file, stream = OUT / f"{o['out']}_probes.json", OUT / f"{o['out']}_round.jsonl"
        file.write_text(stringify(probes), encoding="utf-8")
        stream.write_text("", encoding="utf-8")  # never read an earlier round's results
        print(f"round {rnd}: {len(probes)} designs", flush=True)
        run = subprocess.run([sys.executable, "-m", "design.study", "--designs", str(file), "--workers", o["workers"],
                              "--out", f"{o['out']}_round", "--reuse", reuse], stdin=subprocess.DEVNULL,
                             cwd=OUT.parent.parent)  # -m design.study: from the repo root
        got = read_results(stream)
        with o["all"].open("a", encoding="utf-8") as fh:
            for x in got:  # the baseline too: later rounds reuse it
                fh.write(stringify(x) + "\n")
        errors = [f"e={number(x['design']['e'])} r={number(x['design']['r'])} β={number(x['design']['beta'])}: "
                  f"{x['error']}" for x in got if x.get("error")]
        if run.returncode or errors:
            raise RuntimeError(f"round {rnd}: study failed" + ("\n  " + "\n  ".join(errors) if errors
                                                                else f": exit {run.returncode}"))
        pid = lambda d: f"{_key(d)}/{number(d['beta'])}"  # noqa: E731
        asked = {pid(p) for p in probes}
        seen = {pid(x["design"]) for x in got if not x["design"].get("baseline")}
        lost, extra = [p for p in probes if pid(p) not in seen], sorted(seen - asked)
        if lost or extra:
            raise RuntimeError(f"round {rnd}: results do not match the probes (missing {stringify(lost)}, unexpected {extra})")
        for x in got:
            if x["design"].get("baseline"):
                continue
            s = state[_key(x["design"])]
            if x.get("infeasible"):
                print(f"  e={number(s['e'])} r={number(s['r'])} β={number(x['design']['beta'])}: "
                      f"{x['infeasible']} (not collision-free)")
            if x.get("valid"):
                s["good"] = min(s["good"] if s["good"] is not None else math.inf, x["design"]["beta"])
            else:
                s["bad"] = max(s["bad"], x["design"]["beta"])
                if s["good"] is None:
                    s["step"] *= 2
    table = [{"e": s["e"], "r": s["r"], "beta": s["good"]} for s in state.values()]
    (OUT / f"{o['out']}.json").write_text(pretty(table, 1), encoding="utf-8")
    for e in o["es"]:
        print(f"e={number(e)}", " ".join(f"{number(t['r'])}:{'null' if t['beta'] is None else number(t['beta'])}" for t in table if t["e"] == e))


if __name__ == "__main__":
    main(sys.argv[1:])
