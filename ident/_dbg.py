import json, sys
import numpy as np
from balance.params import drive
from balance.servo import load
from ident import servo, sim, tapfit
from tests.test_ident_servo import model_of

rig = json.load(open("web/assets/rig.json"))
p, fixed = load()
kpm = 1.25
w = sim.World(servo={"kp": p["kp"] * kpm}, seed=1)
run = sim.stream(w, servo.excite, servo.T_END + 0.5)
tap = sim.tap(w)
model = model_of(p, fixed)
onset, data = tapfit.window(tap)
print("rows: kp scale; cols kv scale 0.8 0.9 1.0 1.1 1.2 (j0 1)", flush=True)
for kp in (1.0, 1.1, 1.2, 1.25, 1.3, 1.4):
    print(kp, [round(tapfit.mismatch(data, model(kp, kv, 1.0))[0], 3) for kv in (0.8, 0.9, 1.0, 1.1, 1.2)], flush=True)
print("j0 at truth", [round(tapfit.mismatch(data, model(1.25, 1.0, j))[0], 3) for j in (0.8, 0.9, 1.0, 1.1, 1.2, 1.3)], flush=True)
