"""LAB. Ball tests on a served emulated machine of its own, as the check before a deployment plays them: python lab/dc.py TEST:SEED,... BALLSPEC > FILE.jsonl
What is broken: LAB_STAMP (s the camera's time stamps are late), LAB_SERVO (the drives' kp,kv,delay as shares of the fitted), LAB_LEVEL0 (mm/s², the most the law
believes the table leans: 240; 1 = it never learns a lean).
LAB_LEVEL (deg x,y): the table leans, as REAL's does; the simulator's is level."""
import json, os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from evals.agentbench.hub import Hub
from evals.servedbalance import build_daemon, free_port, told
from host.safety.ladder import loop_health
from host.served.runbundle import tape_file
from host.tapes.runlog import RunLog

tests, ball = sys.argv[1:]
build_daemon()
with Hub(free_port(), 1.0, ("--truth-ball", ball)) as hub:
    told(hub, "power", "enable")
    if lean := os.environ.get("LAB_LEVEL"):  # nobody holds the plate until the first test begins: it lies level in truth, or the ball rolls off
        x, y = (float(v) for v in lean.split(","))
        told(hub, "move", "--target", ",".join(f"{v:g}" for v in (0, 0, 0, y, -x, 0)))
    for test, seed in (one.split(":") for one in tests.split(",")):
        at = time.monotonic()
        r = subprocess.run([sys.executable, "-m", "evals.balltests", test, "--seeds", seed, "--hub", hub.url, "--record", "dc"], capture_output=True, text=True, timeout=400)
        try:
            v = json.loads(r.stdout.strip().splitlines()[-1])
            end = RunLog.read_tape(tape_file(v["run"], hub.state_dir / "tapes"))[1].end or {}
            loop = loop_health(end.get("loop"), "emu").get("loop") or {}
            v["late_pct"] = round(100 * loop["overruns"] / loop["ticks"], 3) if loop else None
        except (IndexError, ValueError, KeyError, OSError) as e:
            v = {"test": test, "seed": seed, "error": f"{type(e).__name__}: {e}; {r.stdout[-300:]} {r.stderr[-900:]}"}
        v["took_s"] = round(time.monotonic() - at, 1)
        print(json.dumps(v, default=float), flush=True)
        print(test, seed, v.get("ok"), v.get("void"), v.get("late_pct"), v["took_s"], v.get("error", "")[-400:], file=sys.stderr, flush=True)
