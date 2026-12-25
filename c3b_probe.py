import json, sys
import numpy as np
from hw.params import drive
from core.rig import rig_of
from host.tapes.runlog import RunLog
from host.tapes.tape import run_meta
from ident import servo
from ident.sim import candidate, chain_delay
rig = rig_of(); ratio = drive(rig, servo.j0())["ratio"]
print("chain_ms", 1e3 * chain_delay(), "nominal", {k: servo.nominal()[1][k] for k in ("kp", "kv", "td")})
def facts(r, name):
    d = np.diff(r.tick_t) * 1e3
    print(name, "ticks", len(d) + 1, "span", r.tick_t[-1] - r.tick_t[0], "dt ms p0/50/99/100", np.percentile(d, [0, 50, 99, 100]).round(3).tolist())
    for i in (0, 3):
        t, q = r.reads(i); g = np.diff(t) * 1e3
        print("  leg", i, "reads", len(t), "gap ms p1/50/99/100", np.percentile(g, [1, 50, 99, 100]).round(3).tolist())
    f = servo.fit(r, ratio)
    print("  fit kp %.3f kv_eff %.3f td_ms %s sd_kp %.3f sd_kv %.3f rms %s" % (f.kp, f.kv, (1e3 * f.td).round(4).tolist(), f.sd["kp"], f.sd["kv"], f.rms.round(4).tolist()), "J_eff", servo.effective(rig, r), "params", servo.params(f, rig, r).tolist())
facts(candidate(servo.nominal()[1]["kp"], servo.nominal()[1]["kv"], servo.nominal()[1]["td"] + chain_delay()), "SIM nominal")
for tape in sys.argv[1:]:
    run = RunLog.from_tape(tape, frames=False); t0 = run_meta(run.meta)["script_t0"]
    run = run.between(t0, run.tick_t[-1])
    print("tape", tape, "t0 to first tick", run.tick_t[0] - t0); facts(run, "TAPE")
    n = [0]
    def noted(*th):
        r = candidate(*th); f = servo.params(servo.fit(r, ratio), rig, r); n[0] += 1
        print("  sim", n[0], "theta", np.round([th[0], th[1], 1e3 * th[2]], 5).tolist(), "f", np.round([f[0], f[1], 1e3 * f[2]], 5).tolist(), flush=True); return r
    try:
        res = servo.indirect(run, ratio, rig, noted, sims=30); print("SOLVED", res.theta.tolist(), "td_own_ms", 1e3 * (res.theta[2] - chain_delay()))
    except servo.NotConverged as e: print("NOT", e)
