"""PROBE. Where a run of the quick simulator went farthest off, tick by tick: python probes/trace.py OUT TEST/SEED/TRUTH[/LEVEL] …"""
import json, math, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lab"))
import numpy as np
import fast
from control.balancer import Balancer

log = []
was = Balancer.__call__


def told(self, t, est):
    out = was(self, t, est)
    log.append((t, float(est.get("lies", 0)), est.get("drag", np.nan), *(est["pull"] if est["ok"] and "pull" in est else (np.nan, np.nan)), *est.get("level", (np.nan, np.nan)), getattr(self, "push", 0.0), float(self.way is not None), t - est.get("seen", t), float(est.get("holds", 0))))
    return out


if __name__ == "__main__":
    Balancer.__call__ = told
    out = sys.argv[1]
    for job in sys.argv[2:]:
        test, seed, truth, *lv = job.split("/")
        log.clear()
        v, rows, base = fast.fly("main", test, int(seed), truth, keep=True, level=(float(lv[0]), 0.0) if lv else None)
        L = np.array(log)
        np.savez_compressed(f"{out}/{test}-{seed}-{truth.replace(":", "+")}{"".join(lv)}.npz", rows=rows[:, :16].astype(np.float32), law=L[:: 4].astype(np.float32), base=base)
        off = np.hypot(rows[:, 1] - rows[:, 7], rows[:, 2] - rows[:, 8])
        k = int(np.argmax(np.where(rows[:, 0] > base + 0.5, off, 0)))
        print("==", job, "ok" if v["ok"] else v.get("fail") or v["void"], f"farthest {off[k]:.0f} mm off at {rows[k, 0] - base:.2f} s")
        print("   t | goal | ball | speed | est off, est speed | tilt a (deg) | bias | lies holds drag | pull | level | push | way | age ms")
        for t in np.arange(rows[k, 0] - 1.6, rows[k, 0] + 0.5, 0.03):
            i, j = int(np.searchsorted(rows[:, 0], t)), int(np.searchsorted(L[:, 0], t))
            if i >= len(rows) or j >= len(L): break
            r, q = rows[i], L[j]
            print(f"{r[0] - base:6.2f} | {r[7]:6.1f} {r[8]:6.1f} | {r[1]:6.1f} {r[2]:6.1f} | {math.hypot(r[3], r[4]):4.0f} | {math.hypot(r[9] - r[1], r[10] - r[2]):4.1f} {math.hypot(r[11], r[12]):4.0f} | {r[5] * 0.00906:5.1f} {r[6] * 0.00906:5.1f} | {r[13]:5.0f} {r[14]:5.0f} | {q[1]:.0f} {q[10]:.0f} {q[2]:4.0f} | {q[3]:5.0f} {q[4]:5.0f} | {q[5]:4.0f} {q[6]:4.0f} | {q[7]:4.0f} | {q[8]:.0f} | {1000 * q[9]:3.0f}")
