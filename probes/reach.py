"""PROBE. The bound on the push of a ball that lies (control/balancer.py PAST_MM, 25): what another one frees and what it costs, on the same seeds. python probes/reach.py OUTDIR MM"""
import os, shutil, subprocess, sys
import numbs
out, mm, only = sys.argv[1], sys.argv[2], (sys.argv + [""])[3]
numbs.V[mm] = [("control/balancer.py", "PAST_MM = 25.0 ", f"PAST_MM = {float(mm)} ")]
d = numbs.tree(mm)
env = {**os.environ, "PYTHONPATH": str(d)}
F, P = ["lab/fast.py", "main"], ["probes/poison.py"]
for what, args in (("G", [*F, "G1,G2", "120-179", "tennis", "--short"]), ("s17", [*F, "G1", "17-17", "tennis"]), ("s23", [*F, "G1", "23-23", "tennis"]),
                   ("b", [*P, "brought@dwell=0.3+more=8,brought@dwell=2+more=8", "tennis", "0.5,1.0,1.5,2.1", "800-859"]),
                   ("h", [*P, "hold@dwell=0.1,hold@dwell=0.3,hold@dwell=0.6,hold@dwell=1.5", "tennis,golf,rand", "1.0,2.1", "800-829"]),
                   ("e", [*P, "endheld,handend,taken", "tennis,rand", "2.1", "800-829"]),
                   ("R", [*F, "G1,G2,H1,H4,H6,F6,F7", "120-149", "rand", "--short"]),
                   ("o", [*P, "outward@dwell=0.3,outward@dwell=1.5", "tennis,golf,rand", "1.0,2.1", "800-829"]),
                   ("w", [*P, "handend,endheld", "rand,tennis", "1.0,2.1", "900-999"]),
                   ("T", [*F, "H1,H4,H6,F1,F5,F7", "120-149", "tennis", "--short"])):
    if only and what not in only:
        continue
    r = subprocess.run([sys.executable, *args, "-j", "4", "-o", f"{out}/{what}.jsonl"], cwd=d, capture_output=True, text=True, env=env)
    print(f"== {mm} {what}\n{(r.stdout or r.stderr)[-6000:]}", flush=True)
shutil.rmtree(d)
