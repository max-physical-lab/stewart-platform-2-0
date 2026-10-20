"""exp: hidden servo truth -> excite stream -> fit; recovered vs injected."""
import json, os, sys, numpy as np
from concurrent.futures import ProcessPoolExecutor
import multiprocessing as mp

CASES = {"base": {}, "kp1.25": {"kp": 1.25}, "kv0.8": {"kv": 0.8}, "td+1.5ms": {"td": 1.5e-3}, "j0x1.6": {"j0": 1.6}, "j0x0.7": {"j0": 0.7}}

def one(name):
    from balance.servo import load
    from ident import servo, sim
    from balance.params import drive
    rig = json.load(open("web/assets/rig.json"))
    ratio = drive(rig, 1.28e-5)["ratio"]
    p, fixed = load()
    mod = CASES[name]
    sv = {}
    if "kp" in mod: sv["kp"] = p["kp"] * mod["kp"]
    if "kv" in mod: sv["kv"] = p["kv"] * mod["kv"]
    if "td" in mod: sv["td"] = p["td"] + mod["td"]
    j0 = fixed["j0"] * mod["j0"] if "j0" in mod else None
    w = sim.World(servo=sv or None, j0=j0, seed=1)
    run = sim.stream(w, servo.excite, servo.T_END + 0.5)
    legs = servo.fit(run, ratio)
    return name, p, fixed, [(l.td, l.kp, l.kv, l.c_acc, l.c_brk, l.gamma, l.rms) for l in legs], [l.sd.tolist() for l in legs]

if __name__ == "__main__":
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 1)), mp_context=mp.get_context("spawn")) as ex:
        res = list(ex.map(one, list(CASES)))
    for name, p, fixed, legs, sds in res:
        a = np.array(legs)
        print(name, "nominal kp %.1f kv %.1f td %.2f ms | mean over legs: td %.2f ms kp %.1f kv %.1f c_acc %.3f c_brk %.3f gamma %.0f | spread(sd) td %.2f kp %.1f kv %.1f c_acc %.3f c_brk %.3f | rms motor rad %.4f" % (
            p["kp"], p["kv"], p["td"] * 1e3, a[:, 0].mean() * 1e3, a[:, 1].mean(), a[:, 2].mean(), a[:, 3].mean(), a[:, 4].mean(), a[:, 5].mean(),
            a[:, 0].std() * 1e3, a[:, 1].std(), a[:, 2].std(), a[:, 3].std(), a[:, 4].std(), a[:, 6].mean()), flush=True)
