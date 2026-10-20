"""study: homing from 'the plate is level here' at K bases (tilt zero), what z it recovers and what is left."""
import json, sys, numpy as np
from balance.kin import CrankIK
from ident.homing import Homing
rig = json.load(open("web/assets/rig.json"))
ik = CrankIK(rig)
H0 = np.array([0, 0, 30, 0, 0, 0.])
def at(*d): return H0 + np.array(list(d) + [0] * (6 - len(d)), float)
SETS = {
 "home": [H0],
 "home+xy4": [H0, at(25, 0), at(-25, 0), at(0, 25), at(0, -25)],
 "home+z+yaw": [H0, at(0, 0, 30), at(0, 0, -20), at(0, 0, 0, 0, 0, 18), at(0, 0, 0, 0, 0, -18)],
 "mixed7": [H0, at(25, 0, 0, 0, 0, 10), at(-25, 0, 0, 0, 0, -10), at(0, 25, 15), at(0, -25, -15), at(0, 0, 30, 0, 0, 18), at(0, 0, -20, 0, 0, -18)],
 "mixed12": [H0, at(25, 0, 0, 0, 0, 10), at(-25, 0, 0, 0, 0, -10), at(0, 25, 15), at(0, -25, -15), at(0, 0, 30, 0, 0, 18), at(0, 0, -20, 0, 0, -18),
             at(20, 20, 25, 0, 0, 0), at(-20, 20, -15), at(20, -20, 25, 0, 0, -15), at(-20, -20, -15, 0, 0, 15), at(0, 0, 10)],
}
TEST = [H0, at(25), at(0, -25), at(0, 0, 0, 15), at(0, 0, 0, 0, -15), at(0, 0, 0, 0, 0, 20), at(0, 0, 15, 10, 10), at(20, 20, -10, -10, 10, -15),
        at(0, 0, 40, 5, 5, 0), at(-25, 0, -10, 0, 0, 0)]
rng = np.random.default_rng(1)
SD = np.radians(float(sys.argv[1]) if len(sys.argv) > 1 else 0.03)
Zsd = float(sys.argv[2]) if len(sys.argv) > 2 else 0.02
print("prior z sd", Zsd, "rad; level meas sd deg", np.degrees(SD))
for name, bases in SETS.items():
    et_, ep_, ez_ = [], [], []
    for trial in range(10):
        z = rng.normal(0, Zsd, 6)
        h = Homing(ik)
        for b in bases:
            sp = h.level_setpoint(b, z)
            h.add_tilt(sp, rng.normal(0, SD, 2), SD)
        zh, cov = h.solve()
        et_.append([np.degrees(h.normal(sp, z - zh)) for sp in TEST])
        ep_.append([h.stands(sp, z - zh) - sp for sp in TEST])
    t = np.abs(np.array(et_)); p = np.abs(np.array(ep_))
    r = lambda a: np.sqrt((a ** 2).mean())
    print(f"{name:11} tilt err deg rms@home {r(t[:,0]):.3f} rms@tests {r(t):.3f} max {t.max():.3f} | pos mm rms {r(p[:,:,:3]):.2f} max {p[:,:,:3].max():.2f} | rpy deg rms {r(p[:,:,3:]):.3f} yaw max {p[:,:,5].max():.2f}")
z = rng.normal(0, Zsd, 6)
u = np.array([np.degrees(np.abs(Homing(ik).normal(sp, z))) for sp in TEST])
print("untrimmed tilt deg per test pose", np.round(u.max(1), 2))
