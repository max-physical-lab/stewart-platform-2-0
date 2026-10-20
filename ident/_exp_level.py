"""exp: the settled Balance hold's setpoint as a level measurement — error vs hidden zero, time to settle."""
import json, os, sys, numpy as np
from concurrent.futures import ProcessPoolExecutor
import multiprocessing as mp

def one(args):
    seed, ball, sd = args
    from balance.kin import CrankIK, pose_rotation
    from ident import level, sim
    from ident.homing import Homing
    rig = json.load(open("web/assets/rig.json"))
    rng = np.random.default_rng(100 + seed)
    z = rng.normal(0, sd, 6)
    w = sim.World(ball=ball, zero=z, seed=seed)
    base = np.array([0, 0, 30, 0, 0, 0.])
    log = sim.balance_at(w, base, 7.0)
    h = Homing(CrankIK(rig))
    eq = level.equilibrium(log["t"], log["cmd"], log["est_pos"], log["est_vel"])
    out = {"seed": seed, "ball": ball, "z": z.tolist()}
    # truth: untrimmed tilt at the zero setpoint (what a level error is), and the plate's tilt over time
    out["tilt0"] = np.degrees(h.normal(base, z)).tolist()
    nrm = np.array([pose_rotation(*p[3:])[:2, 2] for p in log["pose"]])
    out["true_tilt_deg"] = {str(a): np.degrees(nrm[(log["t"] >= a) & (log["t"] < a + .5)].mean(0)).tolist() for a in (0.5, 1, 1.5, 2, 3, 4, 5, 6)}
    if eq:
        out["eq"] = {"t": eq["t"], "se": eq["se"].tolist(), "sp": eq["sp"].tolist(),
                     "kin_tilt_deg": np.degrees(h.normal(eq["sp"], z)).tolist(),
                     "plant_tilt_at_window": np.degrees(nrm[(log["t"] > eq["t"] - level.WINDOW) & (log["t"] <= eq["t"])].mean(0)).tolist()}
    return out

if __name__ == "__main__":
    n = int(sys.argv[1]); sd = float(sys.argv[2])
    cases = [(s, b, sd) for s in range(n) for b in ("golf", "pingpong")]
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 1)), mp_context=mp.get_context("spawn")) as ex:
        res = list(ex.map(one, cases))
    for r in res:
        e = r.get("eq")
        print(r["seed"], r["ball"], "tilt0", np.round(r["tilt0"], 2), "| true tilt by t:", {k: np.round(v, 3).tolist() for k, v in r["true_tilt_deg"].items() if k in ("0.5", "1", "2", "4")},
              "| eq t=%.2f se=%s kin=%s plant=%s" % (e["t"], np.round(e["se"], 3), np.round(e["kin_tilt_deg"], 3), np.round(e["plant_tilt_at_window"], 3)) if e else "NO EQ")
    json.dump(res, open("design/out/ident-level-exp.json", "w"))
