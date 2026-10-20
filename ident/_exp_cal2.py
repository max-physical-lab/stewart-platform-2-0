"""exp: the pinned procedure end to end, a hidden z, sd and ball variants (levels of residual vs holds used)."""
import json, os, sys, time, numpy as np
from concurrent.futures import ProcessPoolExecutor
import multiprocessing as mp
from ident import calibrate as C

def hold(a):
    seed, k, sd, ball = a
    from ident import level, sim
    z = np.random.default_rng(100 + seed).normal(0, sd, 6)
    log = sim.balance_at(sim.World(ball=ball, zero=z, seed=seed), C.BASES[k], C.HOLD_S + 0.2)
    return seed, k, level.equilibrium(log["t"], log["cmd"], log["est_pos"], log["est_vel"])

def stand(a):
    seed, j, sd, ball, cal = a
    from ident import sim
    z = np.random.default_rng(100 + seed).normal(0, sd, 6)
    return seed, j, cal is not None, sim.hold_at(sim.World(ball=ball, zero=z, seed=seed), C.TESTS[j], cal).tolist()

if __name__ == "__main__":
    n, sd, ball = int(sys.argv[1]), float(sys.argv[2]), sys.argv[3]
    from balance.kin import CrankIK
    ik = CrankIK(json.load(open("web/assets/rig.json")))
    t0 = time.time()
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 1)), mp_context=mp.get_context("spawn")) as ex:
        hs = list(ex.map(hold, [(s, k, sd, ball) for s in range(n) for k in range(len(C.BASES))]))
        eq = {}
        for s, k, e in hs: eq.setdefault(s, {})[k] = e
        cals = {}
        for s in range(n):
            miss = [k for k, e in eq[s].items() if e is None]
            print("seed", s, "holds not held:", miss)
            for name, ks in (("fast5", C.FAST), ("all7", range(7))):
                got = [eq[s][k] for k in ks if eq[s][k] is not None]
                cal = C.solve(ik, got); cals[s, name] = cal
                print(" ", name, "model 1σ left:", C.check(ik, cal))
        res = list(ex.map(stand, [(s, j, sd, ball, None) for s in range(n) for j in range(5)] + [(s, j, sd, ball, cals[s, "fast5"].zero) for s in range(n) for j in range(5)] + [(s, j, sd, ball, cals[s, "all7"].zero) for s in range(n) for j in range(5)]))
    out = {}
    for s, j, cal, pose in res: out.setdefault((s, "cal" if cal else "raw", j), pose)
    for s in range(n):
        for tag in ("raw", "cal"):
            e = np.array([np.array(out[s, tag, j]) - C.TESTS[j] for j in range(5)]) if (s, tag, 0) in out else None
        print("seed", s)
    for r in res:
        pass
    # duplicates between fast5/all7 collapse above; print them explicitly
    k = 0
    for tag, cnt in (("raw", n * 5), ("fast5", n * 5), ("all7", n * 5)):
        seg = res[k:k + cnt]; k += cnt
        e = np.array([np.array(p) - C.TESTS[j] for s, j, c, p in seg])
        print(tag, "max |stands-sp|: pos %.3f mm rpy %.3f deg ; rms pos %.3f rpy %.3f" % (np.abs(e[:, :3]).max(), np.abs(e[:, 3:]).max(), np.sqrt((e[:, :3] ** 2).mean()), np.sqrt((e[:, 3:] ** 2).mean())))
    print("total", round(time.time() - t0), "s")
