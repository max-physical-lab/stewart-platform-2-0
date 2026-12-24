import sys, os, time; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from light import *
V = {"today": None, "oracle": dict(fixed=(113., 0., 0.)), "rho": dict(on=("rho",)), "rho+late": dict(on=("rho", "late")), "all": {}}
t0 = time.time()
for lv in ("F2", "F4", "F6"):
    p = program(lv, 0).path
    for late in (0.0, 0.015, 0.04):
        print(lv, f"late {1e3*late:.0f}", " | ".join(f"{k} {r['rms']}/{r['max']} {r['th'] if V[k] is not None else ''}" for k in V for r in [run(p, V[k], late)]), flush=True)
print(time.time() - t0)
