"""LAB. The deploy check's tests on one served emulated machine, their verdicts only: python lab/gate.py HUB BALL TEST:SEED,... [--ctl k=v,...] -o FILE.jsonl
A version made worse on purpose: --ctl, LAB_SERVO (kp,kv,td shares), LAB_STAMP (s the exposure stamps are off)."""
import argparse, json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from evals.agentbench.hub import Hub
from evals.servedbalance import build_daemon, free_port, told
from host.base.rigdata import PARK_POSE

ap = argparse.ArgumentParser()
ap.add_argument("hub", type=int)
ap.add_argument("ball")
ap.add_argument("tests")
ap.add_argument("--ctl")
ap.add_argument("-o", required=True)
a = ap.parse_args()
build_daemon()
with Hub(free_port(), 1.0, ("--truth-ball", a.ball)) as hub, open(a.o, "a") as out:
    told(hub, "power", "enable")
    told(hub, "move", "--target", ",".join(f"{v:g}" for v in PARK_POSE))
    for one in a.tests.split(","):
        test, seed = one.split(":")
        row = {"hub": a.hub, "ball": a.ball, "test": test, "seed": int(seed), "ctl": a.ctl, "lab": {k: v for k, v in os.environ.items() if k.startswith("LAB_")}}
        try:
            told(hub, "sim", "place", "xy=0,0")
            said = hub.cli("mode", "balance", "--test", test, "--seed", seed, *(["--ctl", a.ctl] if a.ctl else []), timeout=200)
            row["ok"], row["said"] = said.get("error") is None, (said.get("error") or {}).get("message", "")[:300]
        except (RuntimeError, TimeoutError, OSError, ValueError, KeyError) as e:
            row["error"] = f"{type(e).__name__}: {e}"[:600]
        out.write(json.dumps(row) + "\n")
        out.flush()
        print(test, seed, row.get("ok"), row.get("said"), row.get("error", ""), flush=True)
