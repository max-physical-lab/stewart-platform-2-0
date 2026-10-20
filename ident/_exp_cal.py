"""exp: Balance holds at K bases -> homing -> residual pose at test setpoints, on the plant (with and without the trim)."""
import json, os, sys, time, numpy as np
from concurrent.futures import ProcessPoolExecutor
import multiprocessing as mp

H0 = np.array([0, 0, 30, 0, 0, 0.])
def at(*d): return H0 + np.array(list(d) + [0] * (6 - len(d)), float)
BASES = [H0, at(25, 0, 0, 0, 0, 10), at(-25, 0, 0, 0, 0, -10), at(0, 25, 15), at(0, -25, -15), at(0, 0, 30, 0, 0, 15), at(0, 0, -25, 0, 0, -15)]
TEST = [H0, at(25), at(0, -25, 0, 0, 0, 12), at(0, 0, 20, 8, -6, 10), at(-15, 15, -20, -10, 8, -12)]
T_HOLD = 3.0
WIN = (1.2, 2.4)

def hold(args):
    seed, k, sd, ball = args
    from ident import sim
    z = np.random.default_rng(100 + seed).normal(0, sd, 6)
    w = sim.World(ball=ball, zero=z, seed=seed)
    log = sim.balance_at(w, BASES[k], T_HOLD)
    t = log["t"]; out = {}
    for name, (a, b) in {"w05": (0.5, 1.0), "w1": (1.0, 1.5), "w12": (1.0, 2.0), "w15": (1.5, 2.5), "w2": (2.0, 3.0)}.items():
        m = (t >= a) & (t < b)
        out[name] = log["cmd"][m].mean(0).tolist()
    return seed, k, out

def test(args):
    seed, j, sd, ball, cal = args
    from ident import sim
    z = np.random.default_rng(100 + seed).normal(0, sd, 6)
    w = sim.World(ball=ball, zero=z, seed=seed)
    return seed, j, (cal is not None), sim.hold_at(w, TEST[j], cal).tolist()

if __name__ == "__main__":
    n, sd, ball = int(sys.argv[1]), float(sys.argv[2]), sys.argv[3]
    nw = int(os.environ.get("SP2_WORKERS", 1))
    from balance.kin import CrankIK
    from ident.homing import Homing
    rig = json.load(open("web/assets/rig.json")); ik = CrankIK(rig)
    ctx = mp.get_context("spawn")
    t0 = time.time()
    with ProcessPoolExecutor(nw, mp_context=ctx) as ex:
        holds = list(ex.map(hold, [(s, k, sd, ball) for s in range(n) for k in range(len(BASES))]))
        print("holds done", round(time.time() - t0), "s", flush=True)
        eqs = {}
        for s, k, o in holds: eqs.setdefault(s, {})[k] = o
        cals, report = {}, []
        for win in ("w05", "w1", "w12", "w15", "w2"):
            for s in range(n):
                z = np.random.default_rng(100 + s).normal(0, sd, 6)
                for subset_name, subset in (("home", [0]), ("all7", range(7)), ("xy+z", [0, 1, 2, 3, 4])):
                    h = Homing(ik)
                    for k in subset:
                        h.add_tilt(np.array(eqs[s][k][win]), np.zeros(2), np.radians(0.03))
                    zh, cov = h.solve()
                    cals[(win, s, subset_name)] = zh
                    et = [np.degrees(h.normal(sp, z - zh)) for sp in TEST]
                    ep = [h.stands(sp, z - zh) - sp for sp in TEST]
                    report.append((win, s, subset_name, np.abs(et).max(), np.abs(np.array(ep)[:, :3]).max(), np.abs(np.array(ep)[:, 3:]).max(),
                                   np.degrees(h.normal(H0, z - zh)).tolist()))
        for r in report:
            print("kin", r[0], "seed", r[1], r[2], "max tilt err %.3f deg, pos %.2f mm, rpy %.3f deg; home tilt err %s" % (r[3], r[4], r[5], np.round(r[6], 3)))
        # plant check with the w12/all7 calibration
        jobs = [(s, j, sd, ball, None) for s in range(n) for j in range(len(TEST))] + \
               [(s, j, sd, ball, cals[("w12", s, "all7")]) for s in range(n) for j in range(len(TEST))]
        res = list(ex.map(test, jobs))
    for s, j, cal, pose in res:
        print("plant seed", s, "test", j, "cal" if cal else "raw", "stands - sp:", np.round(np.array(pose) - TEST[j], 3))
    print("total", round(time.time() - t0), "s")
