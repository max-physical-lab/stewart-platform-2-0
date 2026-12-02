"""P0c-2 certification latency probe (scratch, NOT in the repo). Usage (felix):
  <venv>/bin/python -I p0c2_probe.py <worktree> <out.json> run [reps]     # Run (script start) + Go + plan_home alone
  <venv>/bin/python -I p0c2_probe.py - <out.json> table <json...>         # medians table
In-process, no server, no hello, no delivery.json: the certify worker (host.safety.certify.worker, the process a Run/Go uses) and the
calls the served paths make: realscripts.certified (script_check) + the way-home plan (plan_home, as RealSession.way_home(plan) does);
Go = realmove._ask(walks, 'plan_home', ..., watch=certify.Watch) exactly as realmove.start; plan_home alone = a bare walks.call.
Cold = the worker's process is closed first (certify._close), so the first call includes spawn + Walks build; warm = later calls in the
same worker process. Every call is counted (Worker.call), so #certifications per path is measured, not read."""
import json
import os
import statistics
import sys
import time

pc = time.perf_counter

if sys.argv[3:4] == ["table"]:
    rows = {}
    for f in sys.argv[4:]:
        for r in json.load(open(f))["reps"]:
            rows.setdefault((r["path"], r["phase"]), []).append(r)
    print("| path | phase | n | total median (min–max) s | stage1 median s | stage2 median s | #calls | load1 median |")
    print("|---|---|---|---|---|---|---|---|")
    for (path, phase), rs in rows.items():
        def med(k):
            v = [x[k] for x in rs if x.get(k) is not None]
            return statistics.median(v) if v else float("nan")
        tot = [x["total"] for x in rs]
        print(f"| {path} | {phase} | {len(rs)} | {med('total'):.2f} ({min(tot):.2f}–{max(tot):.2f}) | {med('s1'):.2f} | {med('s2'):.2f} | {rs[0]['calls']} | {med('load1'):.2f} |")
    sys.exit(0)

WT, OUT = sys.argv[1], sys.argv[2]
REPS = int(sys.argv[4]) if len(sys.argv) > 4 else 5
sys.path.insert(0, WT)
os.chdir(WT)
os.environ.setdefault("SP2_STATE_DIR", os.path.join(os.path.dirname(os.path.abspath(OUT)), "state"))
os.makedirs(os.environ["SP2_STATE_DIR"], exist_ok=True)

import numpy as np  # noqa: E402
from host.base import worker as wk  # noqa: E402
from host.base.rate import HOST_HZ  # noqa: E402
from host.base.rigdata import MOVE_SPEED  # noqa: E402
from host.rules.excite import home as stream_home  # noqa: E402
from host.safety import certify  # noqa: E402
from host.served import realmove, realscripts  # noqa: E402
from space.runtime import server  # noqa: E402

CALLS: list[str] = []
_orig_call = wk.Worker.call


def _counted(self, name, *a, **k):
    CALLS.append(name)
    return _orig_call(self, name, *a, **k)


wk.Worker.call = _counted

SIG = server().signature
HOME = np.asarray(stream_home(), float)
TARGET = HOME + np.array([0.0, 0.0, 10.0, 0.0, 0.0, 0.0])
SPEED = float(MOVE_SPEED["platform"])
SCRIPTS = list(realscripts.REGISTRY)
print("signature", SIG, "home", HOME.round(3).tolist(), "scripts", SCRIPTS, "speed", SPEED, flush=True)


def reset(cold):
    if cold:
        certify._close()


def rep(path, phase, i, fn):
    CALLS.clear()
    l0 = os.getloadavg()[0]
    t0 = pc()
    try:
        s1, s2 = fn()
        err = None
    except Exception as e:  # a refusal is a measurement too (the time to it)
        s1, s2, err = None, None, f"{type(e).__name__}: {str(e)[:160]}"
    t1 = pc()
    return {"path": path, "phase": phase, "rep": i, "total": t1 - t0, "s1": s1, "s2": s2, "err": err, "calls": list(CALLS), "load0": l0, "load1": os.getloadavg()[0]}


def run_fn(name, cold_flag):
    def f():
        pr = realscripts.params_for(name, {})
        w = certify.worker(SIG)
        a0 = pc()
        plan, got = realscripts.certified(w, name, pr, HOME, HOST_HZ)  # script_check
        a1 = pc()
        plan(HOME.copy(), HOME, HOST_HZ)  # way home: plan_home (as RealSession.way_home(plan) makes it)
        a2 = pc()
        return a1 - a0, a2 - a1
    return f


def go_fn():
    w = certify.worker(SIG)
    watch = certify.Watch({"move": TARGET.tolist(), "mode": "move"}, w)
    a0 = pc()
    realmove._ask(w, "plan_home", HOME, TARGET, HOST_HZ, SPEED, watch=watch)
    return pc() - a0, None


def plan_fn():
    w = certify.worker(SIG)
    a0 = pc()
    w.call("plan_home", HOME, HOME, HOST_HZ, SPEED).result(realscripts.LIMIT)  # zero-length: no budget read (delivery.json)
    return pc() - a0, None


def main():
    out = {"proc": "felix", "commit": "0d8ada52", "cpu_count": os.cpu_count(), "python": sys.version.split()[0], "signature": SIG, "reps": []}
    t_start = pc()

    def emit(r):
        out["reps"].append(r)
        print(r["path"], r["phase"], r["rep"], round(r["total"], 2), r["calls"], flush=True)
        json.dump(out, open(OUT, "w"), indent=1)

    parts = os.environ.get("PARTS", "run,go,plan").split(",")
    for name in (SCRIPTS if "run" in parts else []):
        for phase in ("cold", "warm"):
            for i in range(REPS):
                reset(phase == "cold")
                emit(rep(f"run:{name}", phase, i, run_fn(name, phase == "cold")))
    for phase in ("cold", "warm") if "go" in parts else ():
        for i in range(REPS):
            reset(phase == "cold")
            emit(rep("go:move", phase, i, go_fn))
    for phase in ("cold", "warm") if "plan" in parts else ():
        for i in range(REPS):
            reset(phase == "cold")
            emit(rep("plan_home", phase, i, plan_fn))
    out["wall_s"] = pc() - t_start
    json.dump(out, open(OUT, "w"), indent=1)
    certify._close()
    print("done", round(out["wall_s"], 1), flush=True)


if __name__ == "__main__":
    main()
