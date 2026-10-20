"""exp: hidden servo truth -> excite stream -> joint fit; recovered vs injected."""
import json, os, sys, time, numpy as np
from concurrent.futures import ProcessPoolExecutor
import multiprocessing as mp

CASES = {"base": {}, "kp1.25": {"kp": 1.25}, "kv0.8": {"kv": 0.8}, "td+1.5ms": {"td": 1.5e-3}, "j0x1.6": {"j0": 1.6}, "j0x0.7": {"j0": 0.7},
         "mix": {"kp": 0.85, "kv": 1.2, "td": 0.7e-3, "j0": 1.3}}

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
    t0 = time.time()
    f = servo.fit(run, ratio)
    jr = servo.reflected(rig)
    jre = servo.effective(rig, run)
    return name, p, fixed, f, (jr, jre), time.time() - t0

if __name__ == "__main__":
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 1)), mp_context=mp.get_context("spawn")) as ex:
        res = list(ex.map(one, list(CASES)))
    for name, p, fixed, f, jr, dt in res:
        jr, jre = jr
        j0s = f.j0(fixed["j0"], jre)
        mod = CASES[name]
        jr_ratio = jr.mean() / fixed["j0"]
        rho_true = (fixed["j0"] * mod.get("j0", 1.0)) / (fixed["j0"] * mod.get("j0", 1.0) + jre)
        print("%-9s kp %.0f (true %.0f) | kv_eff %.0f±%.0f (true %.0f) | td %.2f ms mean, ±%.2f spread (true %.2f + path) | J0 %.3f x nominal (true %.2f) | c_acc %.3f c_brk %.3f | rms %.4f rad | Jr/J0 diag %.3f eff %.3f | fit %.0f s" % (
            name, f.kp, p["kp"] * mod.get("kp", 1), f.kv, f.sd["kv"], p["kv"] * mod.get("kv", 1) * rho_true, f.td.mean() * 1e3, f.td.std() * 1e3,
            (p["td"] + mod.get("td", 0)) * 1e3, j0s / fixed["j0"], mod.get("j0", 1.0), f.c_acc, f.c_brk, f.rms.mean(), jr_ratio, jre / fixed["j0"], dt), flush=True)
