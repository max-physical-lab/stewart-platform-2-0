import json, sys
import numpy as np
from balance.params import drive
from balance.servo import load
from ident import servo, sim, tapfit
from tests.test_ident_servo import model_of

rig = json.load(open("web/assets/rig.json"))
p, fixed = load()
kpm = float(sys.argv[1]) if len(sys.argv) > 1 else 1.25
w = sim.World(servo={"kp": p["kp"] * kpm}, seed=1)
run = sim.stream(w, servo.excite, servo.T_END + 0.5)
tap = sim.tap(w)
ratio = drive(rig, fixed["j0"])["ratio"]
f0 = servo.fit(run, ratio)
jr = servo.effective(rig, run)
print("truth kp", p["kp"] * kpm, "kv", p["kv"], "| f0 kp", f0.kp, "kv_eff", f0.kv, "j0", f0.j0(fixed["j0"], jr) / fixed["j0"], flush=True)
model = model_of(p, fixed)
onset, data = tapfit.window(tap)
for s in ([kpm, 1, 1], [f0.kp / p["kp"], f0.kv / p["kv"], 1], [1, 1, 1], [kpm * .85, 1, 1], [kpm * .95, 1, 1]):
    tr = model(*s)
    print(s, "mismatch", tapfit.mismatch(data, tr), flush=True)
