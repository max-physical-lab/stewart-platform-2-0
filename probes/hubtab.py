"""A line a ball test of lab/hub.py's rows."""
import json, sys
for f in sys.argv[1:]:
    for l in open(f):
        r = json.loads(l)
        s = r.get("said") or {}
        rail = s.get("rail") or {}
        path = s.get("path") or {}
        print(r["test"], r["truth"], r["seed"], "at", r["at"], "ok" if s.get("ok") else "void" if s.get("void") else "--", "| void", s.get("void"), "| fail", s.get("fail"), "| rail", rail.get("contacts"), "| path", path.get("rms_mm"), path.get("max_mm"),
              "| settle", [e.get("settle_s") for e in (s.get("steps") or {}).get("each", [])], "| back", [p.get("back_s") for p in s.get("pushes") or []], "| ended", r.get("ended"), "late%", r.get("late_pct"), "late", r.get("late"), "lean", round(r.get("lean") or 0, 2), "tiltv", [round(v, 1) for v in r.get("tilt_v") or []], "limits", str(r.get("limits"))[:200], "err", str(r.get("err") or r.get("error"))[:300])
import glob, os
import numpy as np
print("-- plate and ball (npz): start tilt, end tilt, most; ball first seen at mm, its speed, farthest, last")
for f in sorted(glob.glob(os.path.dirname(sys.argv[1]) + "/*.npz")):
    z = np.load(f)
    p, b = np.hypot(*z["pose"].astype(float).T), z["ball"]
    b = b[np.isfinite(b).all(1)] if len(b) else np.zeros((0, 3))
    if not len(p) or len(b) < 8:
        print(os.path.basename(f), "no ball", len(b)); continue
    r = np.hypot(b[:, 1], b[:, 2])
    v = np.hypot(*(b[5, 1:] - b[0, 1:])) / max(b[5, 0] - b[0, 0], 1e-3)
    print(os.path.basename(f)[:-4], f"start {p[0]:.2f} end {p[-1]:.2f} most {p.max():.1f} | first {r[0]:.1f} mm {v:.0f} mm/s far {r.max():.0f} last {r[-1]:.1f} n {len(b)}")
