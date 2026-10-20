import json
import numpy as np
from scipy.optimize import least_squares
from balance.params import drive
from balance.servo import load
from ident import servo, sim, tapfit
from tests.test_ident_servo import model_of

rig = json.load(open("web/assets/rig.json"))
p, fixed = load()
w = sim.World(servo={"kp": p["kp"] * 1.25}, seed=1)
run = sim.stream(w, servo.excite, servo.T_END + 0.5)
tap = sim.tap(w)
ratio = drive(rig, fixed["j0"])["ratio"]
f0 = servo.fit(run, ratio)
j0n, jr = fixed["j0"], servo.effective(rig, run)
j0_c = f0.j0(j0n, jr)
model = model_of(p, fixed)
onset, data = tapfit.window(tap)
scale = float(np.sqrt(np.mean(np.concatenate([d for _, d in data]) ** 2)))
cache = {}
def trace(z):
    k = tuple(np.round(z, 9))
    if k not in cache:
        cache[k] = model(*np.exp(z))
    return cache[k]
def parts(x):
    z, shift = x[:3], x[3]
    kp, kv, j0 = np.exp(z)
    rho = j0 * j0n / (j0 * j0n + jr)
    wv = tapfit.residuals(data, trace(z), shift, scale) / servo.SD_WAVE
    wv = wv / np.sqrt(len(wv))
    pr = np.r_[np.log(kp * p["kp"] / f0.kp) / servo.SD_MULTISINE, np.log(kv * p["kv"] * rho / f0.kv) / servo.SD_MULTISINE, np.log(j0 * j0n / j0_c) / servo.SD_J0]
    return wv, pr
x0 = np.r_[np.log([f0.kp / p["kp"], f0.kv * (j0_c + jr) / j0_c / p["kv"], j0_c / j0n]), 0.0]
print("x0 scales", np.exp(x0[:3]).round(3), "f0 kp", f0.kp, "kv_eff", f0.kv, "j0c", j0_c / j0n, flush=True)
for a in servo.GRID:
    row = []
    for b in servo.GRID:
        wv, pr = parts(x0 + np.array([a, b, 0, 0]))
        row.append("%.1f+%.1f" % (np.sum(wv**2), np.sum(pr**2)))
    print("kp%+.1f" % a, row, flush=True)
for s in ([1.25, 1.0, 1.0], [1.25, 1.0, 1.04]):
    wv, pr = parts(np.r_[np.log(s), 0.0])
    print("truth", s, "%.1f+%.1f" % (np.sum(wv**2), np.sum(pr**2)), flush=True)
res = lambda x: np.concatenate(parts(x))
sol = least_squares(res, x0, x_scale=[0.1, 0.1, 0.1, 0.002], diff_step=[0.02, 0.02, 0.02, 0.2], max_nfev=12)
print("from x0:", np.exp(sol.x[:3]).round(3), sol.x[3], sol.cost, sol.nfev, sol.message, flush=True)
x1 = np.r_[np.log([1.25, 1.0, 1.0]), 0.0]
sol = least_squares(res, x1, x_scale=[0.1, 0.1, 0.1, 0.002], diff_step=[0.02, 0.02, 0.02, 0.2], max_nfev=12)
print("from truth:", np.exp(sol.x[:3]).round(3), sol.x[3], sol.cost, sol.nfev, sol.message, flush=True)
