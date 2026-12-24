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
