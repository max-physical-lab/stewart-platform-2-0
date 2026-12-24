import sys, glob, collections, numpy as np
from host.tapes import tape
from host.safety.accel import guard_readings, A_PLAN, A_LIM
for p in sorted(x for d in sys.argv[1:] for x in glob.glob(d + "/state/tapes/*.tape.mcap")):
    f = tape.read(p); ev = f.events
    c = collections.Counter(e["type"] for e in ev)
    s = [e for e in ev if e["type"] == "sent"]
    t, q = np.array([e["t"] for e in s]), np.array([e["q"] for e in s]); k = np.r_[True, np.diff(t) > 1e-6]; t, q = t[k], q[k]
    v, a = guard_readings(t, q); am = a.max(1); dt = np.diff(t)
    lg = [{**e, "type": e["what"]} for e in ev if e["type"] == "log"]; ft = [e for e in lg if e["type"] == "ball_test"]; t0 = ft[0]["t"] if ft else t[0]
    push = [round(e["t"] - t0, 3) for e in lg if e["type"] == "push"]; pd = [round(e["t"] - t0, 3) for e in lg if e["type"] == "put_down"]
    sp = np.array([x["setpoint"] for x in f.ticks]); age = max(x.get("aim_age_ms") or 0 for x in f.ticks)
    tq = np.array([x["t"] for x in f.ticks])
    odd = {k: n for k, n in c.items() if k not in ("sent", "frame", "ball_test", "push", "put_down", "target")}
    fault = [str(e)[:200] for e in ev if e["type"] == "log" and any(w in str(e) for w in ("trip", "fault", "watchdog", "put_down"))]
    print(p.split("/")[-1][:-10], "sent", len(t), "dt ms max %.2f" % (dt.max() * 1e3), "v %.1f a %.0f at %.2f of %.0f over %d" % (v.max(), am.max(), t[2:][am.argmax()] - t0, A_PLAN, (am > A_PLAN).sum()),
          "| pushes", push, "put_down", pd, "| last setpoint", np.round(sp[-1, 3:5], 2), "first", np.round(sp[0, 3:5], 2), "aim age %.0f ms" % age, "| end", f.end.get("why") if isinstance(f.end, dict) else f.end, odd, fault)
