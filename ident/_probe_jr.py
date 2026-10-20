"""probe: the load the plate and legs put on each crank (reflected to the motor), against the rotor's J0."""
import json, numpy as np
from balance.params import drive
from balance.servo import load
from host.dynamics import Dynamics
rig = json.load(open("web/assets/rig.json"))
p, fixed = load()
d = drive(rig, fixed["j0"])
dyn = Dynamics(rig)
for pose in ([0, 0, 30, 0, 0, 0], [0, 0, 60, 0, 0, 0], [20, 0, 30, 10, 0, 0]):
    M = dyn.model(np.array(pose, float))["M"]
    jr = (np.diag(M) - d["inertia"]) / (d["efficiency"] * d["ratio"] ** 2)
    print(pose, "armature", d["inertia"], "eta", d["efficiency"], "N", d["ratio"], "Jr/J0 per leg", np.round(jr / fixed["j0"], 3), "diag M", np.round(np.diag(M), 5))
