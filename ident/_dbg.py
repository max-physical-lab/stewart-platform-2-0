import numpy as np
from balance.ball import BALLS
from ident.ball import fit_law
from returning.strike import Law, law as law_of
from tests.test_ident_ball import BALL, VN, VT, throws

nominal = law_of(BALL)
for sdn in (0.012, 0.025):
    for reps in (3, 5, 7, 9):
        errs = []
        for seed in range(8):
            scale, mu = [(1.0, 0.4), (0.94, 0.55), (1.05, 0.3)][seed % 3]
            truth = Law(nominal.e_v, tuple(scale * np.asarray(nominal.e_val)), nominal.lam, mu, "hidden")
            v_in, v_out = throws(truth, sdn, np.random.default_rng(seed), reps)
            rec = fit_law("golf", v_in, v_out)
            got, want = np.array(rec["e_val"]), np.interp(rec["e_v"], truth.e_v, truth.e_val)
            errs.append(np.abs(got / want - 1))
        errs = np.array(errs)
        print("arc noise %.0f mm/s, %3d throws: e error per cell (rms over fits)" % (sdn * 1e3, reps * 24), np.sqrt((errs ** 2).mean(0)).round(3), "e_v", np.round(rec["e_v"], 1), "| max over all", errs.max().round(3), flush=True)
