"""PROBE (review of law-push 077afcd42). PAST_MM 50 against 25 where the target is near the rail: the ball held by a hand at some place inside of it and let go, or lying there by its own friction when the
target comes; and the levels of G with their far points. On the same seeds. python probes/out50.py OUTDIR MM hand|laid|far"""
import json, os, shutil, statistics as st, subprocess, sys
import numbs
out, mm, what = sys.argv[1:4]
numbs.V[mm] = [("control/balancer.py", "PAST_MM = 50.0 ", f"PAST_MM = {float(mm)} ")]
d = numbs.tree(mm)
env = {**os.environ, "PYTHONPATH": str(d)}
PLACES = [(85, 40), (85, 60), (85, 70), (100, 40), (100, 60), (100, 75), (100, 85)]
F, P = ["lab/fast.py", "main"], ["probes/poison.py"]
JOBS = {
    "hand": [[*P, ",".join(f"outward@to={a}+at={b}+dwell=1.5" for a, b in PLACES), "tennis,golf,rand", "1.0,2.1", "800-829"]],
    "laid": [[*P, ",".join(f"outward@to={a}+at={b}+dwell=0.3+laid=1.0" for a, b in PLACES), "tennis,rand", "1.0,2.1", "800-839"]],
    "far": [[*F, "G2,G4,G5,G6", "120-179", "rand", "--short"], [*F, "G4,G5,G6", "120-159", "tennis", "--short"]],
}
for n, args in enumerate(JOBS[what]):
    f = f"{out}/{what}{n}-{mm}.jsonl"
    r = subprocess.run([sys.executable, *args, "-j", "4", "-o", f], cwd=d, capture_output=True, text=True, env=env)
    print(f"== PAST_MM {mm} {what}{n} rc {r.returncode}", flush=True)
    if r.returncode or args[0] == "lab/fast.py":
        print((r.stdout or r.stderr)[-5000:], flush=True)
        continue
    T = {}
    for x in map(json.loads, open(f)):
        T.setdefault((x["case"], x["truth"], x["lean"]), []).append(x)
    for k, v in T.items():
        b = [x["beyond"] for x in v]
        print(f"{k[0]:44} {k[1]:7}{k[2]} n{len(v)} runs on the rail {sum(x['hits'] > 0 for x in v):2} farthest med {st.median(b):4.0f} worst {max(b):4.0f} over 110 mm {sum(q > 110 for q in b):2} | not within 10 mm at the end {sum(x['rest'] > 10 for x in v):2}", flush=True)
shutil.rmtree(d)
