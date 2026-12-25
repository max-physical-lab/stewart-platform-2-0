"""PROBE. One change at a time to the law, to isolate what leans the plate too far against a hand: python probes/handcause.py OUTDIR VARIANT[,VARIANT…]
sure: every ball is told to lie as one with a known friction is; faint: a ball with little drag may lie too; drag: no drag above 150 is believed;
pull: no place pulls more than 350; early: the push's limit holds for a ball that is only slow, too."""
import os, shutil, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numbs
K, B = "control/kfkernel.py", "control/balancer.py"
numbs.V.update({
    "sure": [(K, "    if holds(x, P):\n        yes", "    if True:\n        yes")],
    "faint": [(K, "yes = x[8] >= FAINT and v < UNSURE_V", "yes = v < UNSURE_V")],
    "drag": [(K, "x[8] = min(max(x[8], 0.0), DRAG_MAX)", "x[8] = min(max(x[8], 0.0), 150.0)")],
    "pull": [(K, "PULL_SD = 2.0", "PULL_SD = 1.0")],
    "faintdrag": [(K, "yes = x[8] >= FAINT and v < UNSURE_V", "yes = v < UNSURE_V"), (K, "x[8] = min(max(x[8], 0.0), DRAG_MAX)", "x[8] = min(max(x[8], 0.0), 150.0)")],
})
numbs.V["suredrag"] = numbs.V["sure"] + numbs.V["drag"]
numbs.V["pulldrag"] = numbs.V["pull"] + numbs.V["drag"]
if __name__ == "__main__":
    out, t0 = sys.argv[1], time.time()
    for name in sys.argv[2].split(","):
        d = numbs.tree(name)
        env = {**os.environ, "PYTHONPATH": str(d)}
        r = subprocess.run([sys.executable, "probes/carry.py"], cwd=d, capture_output=True, text=True, env=env)
        print(f"== {name} carry ({time.time() - t0:.0f} s)\n" + "\n".join(l for l in (r.stdout or r.stderr[-1500:]).split("\n") if "hold 0.6" in l or "Error" in l), flush=True)
        r = subprocess.run([sys.executable, "probes/poison.py", "hold@dwell=0.1,hold@dwell=0.3,hold@dwell=0.6,hold@dwell=1.5", "tennis,golf", "0.5,1.5", "600-629", "-j", "4", "-o", f"{out}/{name}.jsonl"], cwd=d, capture_output=True, text=True, env=env)
        print(f"== {name} hold ({time.time() - t0:.0f} s)\n" + "\n".join(l[:200] for l in (r.stdout.strip() or r.stderr[-1500:]).split("\n")), flush=True)
        shutil.rmtree(d)
