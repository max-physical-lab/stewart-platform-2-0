"""What the machine says in each state an operator meets: one emulated hub, every reply printed (agentbench round of 2026-12-25; not for main)."""

import json
import subprocess
import sys
import time

from evals.agentbench.hub import ROOT, Hub

port = int(sys.argv[1])


def say(hub, *a, full=False, who=None):
    argv = ["uv", "run", "python", "-m", "host.client", "--hub", hub.url, *(["--who", who] if who else []), *a, *(["--full"] if full else [])]
    t = time.time()
    p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=200)
    print(f"$ {' '.join(a)}   rc={p.returncode} {time.time() - t:.1f}s {len(p.stdout)}B\n{p.stdout.strip()[:5000]}\n{p.stderr.strip()[-600:]}\n", flush=True)


T = "5.5,0,32.5,1,0,0"
with Hub(port, 0.5) as hub:
    print("===== fresh"); say(hub, "verbs"); say(hub, "status"); say(hub, "power", "enable"); say(hub, "move", "--target", "home"); say(hub, "move", "--help"); say(hub, "power", "--help")
    print("===== fault injected"); say(hub, "power", "inject"); time.sleep(2); say(hub, "status"); say(hub, "readiness"); say(hub, "move", "--target", T); say(hub, "power", "clear"); say(hub, "power", "enable"); say(hub, "move", "--target", T)
    print("===== stop"); say(hub, "power", "stop"); say(hub, "status"); say(hub, "move", "--target", "home"); say(hub, "power", "enable"); say(hub, "move", "--target", "home")
    print("===== motor supply off"); say(hub, "power", "release"); say(hub, "power", "motor", "off"); time.sleep(3); say(hub, "status"); say(hub, "readiness"); say(hub, "power", "enable"); say(hub, "move", "--target", T); say(hub, "power", "motor", "on"); time.sleep(6); say(hub, "status"); say(hub, "power", "enable"); say(hub, "move", "--target", "home")
    print("===== busy, another client's"); say(hub, "routines", "compile", "sweep", "--params", json.dumps({"secs": 60}), "--save", "long"); hub.background("run", "--routine", "long", who="operator-b"); time.sleep(12)
    say(hub, "status"); say(hub, "move", "--target", T); say(hub, "stop-script"); say(hub, "status"); say(hub, "move", "--target", "home")
    print("===== balance"); say(hub, "mode", "balance", "--secs", "6", "--at", "10,0"); say(hub, "sim", "place", "xy=-30,10"); say(hub, "sense"); say(hub, "mode", "balance", "--secs", "8", "--at", "10,0", "--record", "look1"); say(hub, "runs", "list"); say(hub, "runs", "get", "look1")
    print("===== refused"); say(hub, "move", "--target", "0,0,0,0,0,0"); say(hub, "move", "--target", "0,0,90,0,0,0"); say(hub, "move", "--target", "0,0,32.5,40,0,0"); say(hub, "run", "nosuch")
    print("===== zeros doubted"); say(hub, "cal", "zeros-inject", "--reason", "leg 4 reads 1.8 deg from where its zero says it stands (still check)"); say(hub, "status"); say(hub, "move", "--target", T); say(hub, "cal", "status")
