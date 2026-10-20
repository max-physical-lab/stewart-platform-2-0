"""study: tilt-only homing at K poses — what z it recovers and what is left (no sim stack; kinematics)."""
import json, sys, numpy as np
from balance.kin import CrankIK, ZERO
from ident.homing import Homing
rig = json.load(open("web/assets/rig.json"))
ik = CrankIK(rig)
H0 = np.array([0, 0, 30, 0, 0, 0.])
SETS = {
 "home": [H0],
 "home+tilts": [H0, H0 + [0, 0, 0, 12, 0, 0], H0 + [0, 0, 0, -12, 0, 0], H0 + [0, 0, 0, 0, 12, 0], H0 + [0, 0, 0, 0, -12, 0]],
 "home+xy": [H0, H0 + [25, 0, 0, 0, 0, 0], H0 + [-25, 0, 0, 0, 0, 0], H0 + [0, 25, 0, 0, 0, 0], H0 + [0, -25, 0, 0, 0, 0]],
 "home+z+yaw": [H0, H0 + [0, 0, 30, 0, 0, 0], H0 + [0, 0, -20, 0, 0, 0], H0 + [0, 0, 0, 0, 0, 18], H0 + [0, 0, 0, 0, 0, -18]],
 "mixed8": [H0, H0 + [25, 0, 0, 8, 0, 0], H0 + [-25, 0, 0, -8, 0, 0], H0 + [0, 25, 0, 0, 8, 0], H0 + [0, -25, 0, 0, -8, 0],
            H0 + [0, 0, 30, 0, 0, 15], H0 + [0, 0, -20, 0, 0, -15], H0 + [15, 15, 10, 10, -10, 10]],
}
TEST = [H0, H0 + [25, 0, 0, 0, 0, 0], H0 + [0, -25, 0, 0, 0, 0], H0 + [0, 0, 0, 15, 0, 0], H0 + [0, 0, 0, 0, -15, 0],
        H0 + [0, 0, 0, 0, 0, 20], H0 + [0, 0, 15, 10, 10, 0], H0 + [20, 20, -10, -10, 10, -15]]
rng = np.random.default_rng(1)
SD_TILT = np.radians(float(sys.argv[1]) if len(sys.argv) > 1 else 0.03)
Zsd = 0.02
for name, poses in SETS.items():
    errs_t, errs_p, covt = [], [], []
    for trial in range(12):
        z = rng.normal(0, Zsd, 6)
        h = Homing(ik)
        for sp in poses:
            n = h.normal(sp, z) + rng.normal(0, SD_TILT, 2)
            h.add_tilt(sp, n, SD_TILT)
        zh, cov = h.solve()
        # residual after trim = z - zh, evaluated at TEST poses
        et = [np.degrees(h.normal(sp, z - zh)) for sp in TEST]
        ep = [h.stands(sp, z - zh) - sp for sp in TEST]
        errs_t.append(np.abs(et)); errs_p.append(np.abs(ep))
    t = np.array(errs_t); p = np.array(errs_p)
    print(f"{name:12} tilt err deg: home rms {np.sqrt((t[:,0]**2).mean()):.3f} max-over-tests mean {t.max(axis=(1,2)).mean():.3f} | pose err mm/deg rms over tests xyz {np.sqrt((p[:,:,:3]**2).mean()):.2f}  rpy {np.sqrt((p[:,:,3:]**2).mean()):.3f}  max-home-xyz {np.abs(p[:,0,:3]).max():.2f}")
# untrimmed baseline
t0 = [np.degrees(np.abs(Homing(ik).normal(TEST[0], rng.normal(0, Zsd, 6)))) for _ in range(12)]
print("untrimmed home tilt rms deg", np.sqrt(np.mean(np.square(t0))))
