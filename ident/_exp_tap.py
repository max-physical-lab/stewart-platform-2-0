"""exp: the tap ring (f, σ) against the drive, variants of the fitted drive."""
import multiprocessing as mp
import os
from concurrent.futures import ProcessPoolExecutor

V = {"nominal": (1, 1, 0, 1), "kv0.8": (1, 0.8, 0, 1), "kv1.25": (1, 1.25, 0, 1), "kp0.8": (0.8, 1, 0, 1), "kp1.25": (1.25, 1, 0, 1),
     "j0x1.3": (1, 1, 0, 1.3), "j0x0.75": (1, 1, 0, 0.75), "td+0.7ms": (1, 1, 0.7e-3, 1), "kv0.4": (1, 0.4, 0, 1), "kv2.5": (1, 2.5, 0, 1)}


def one(name):
    from balance.servo import load
    from ident import sim, tap
    p, fixed = load()
    kp, kv, td, j0 = V[name]
    w = sim.World(servo={"kp": p["kp"] * kp, "kv": p["kv"] * kv, "td": p["td"] + td}, j0=fixed["j0"] * j0, seed=1)
    run = sim.tap(w)
    return name, tap.ring(run)


if __name__ == "__main__":
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 4)), mp_context=mp.get_context("spawn")) as ex:
        for name, r in ex.map(one, V):
            print("%-9s f %.2f Hz  sigma %.1f /s  rms %.2e rad  onset %.3f s" % (name, r["f_hz"], r["sigma"], r["rms"], r["onset"]), flush=True)
