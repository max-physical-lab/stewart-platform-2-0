import sys, numpy as np
from concurrent.futures import ProcessPoolExecutor
from evals import montecarlo as mc
from evals.scenarios import run
from evals.perturb import parse
def one(a):
    i, case, ball, cam, pert = a
    m, log = run(case, ball, camera=cam, seed=i, perturb=parse(pert))
    A = np.degrees(log["joints"][0, :, 0]); flip = int((np.abs(np.abs(A) - 12.4) > 5).sum())
    return i, flip, bool(m["lost"] or m["settle"] is None)
if __name__ == "__main__":
    pert = sys.argv[1]; n = int(sys.argv[2]); rng = np.random.default_rng(5)
    jobs = [(i, *mc.draw(rng), pert) for i in range(n)]
    with ProcessPoolExecutor(3) as ex: rs = list(ex.map(one, jobs))
    t = {}
    for i, f, bad in rs: t[(f > 0, bad)] = t.get((f > 0, bad), 0) + 1
    print(pert, "(boot flip, failed): count", t)
