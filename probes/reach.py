"""PROBE. The bound on the push (control/balancer.py PAST_MM) at 25, as it is, and twice that: what it frees and what it costs. python probes/reach.py OUTDIR"""
import os, shutil, subprocess, sys
import numbs
numbs.V.update({"25": [], "50": [("control/balancer.py", "PAST_MM = 25.0 ", "PAST_MM = 50.0 ")]})
out = sys.argv[1]
for name in ("50",):
    d = numbs.tree(name)
    env = {**os.environ, "PYTHONPATH": str(d)}
    for what, args in (("G", ["lab/fast.py", "main", "G1,G2", "120-179", "tennis", "-j", "4", "--short"]), ("s17", ["lab/fast.py", "main", "G1", "17-17", "tennis"]),
                       ("b", ["probes/poison.py", "brought@dwell=0.3+more=8", "tennis", "0.5,1.0,1.5,2.1", "800-899", "-j", "4"]), ("h", ["probes/poison.py", "hold@dwell=0.3,hold@dwell=1.5", "tennis,golf", "1.0,2.1", "800-829", "-j", "4"])):
        r = subprocess.run([sys.executable, *args, "-o", f"{out}/{what}{name}.jsonl"], cwd=d, capture_output=True, text=True, env=env)
        print(f"== {name} {what}\n{(r.stdout or r.stderr)[-2500:]}", flush=True)
    shutil.rmtree(d)
