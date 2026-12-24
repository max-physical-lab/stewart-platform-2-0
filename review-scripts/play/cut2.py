"""Paths on an emulated hub cut by the page that started them, at a set time of the tape. cut2.py URL"""
import sys, time, json
from host.client.api import Client, Refused
U = sys.argv[1]
def st(c): 
    h = c._frame["host"]; return h
def new():
    n = 0
    while True:
        try: return Client(U, timeout=60, who="path-play")
        except TimeoutError:
            n += 1
            if n > 4: raise
c = new(); c.claim(timeout=20)
try: c.power("enable", timeout=20)
except Exception as e: print("enable", e)
def ball(c):
    b = (c._frame.get("sim") or {}).get("ball"); return b and {k: [round(x, 1) for x in b[k]] if isinstance(b[k], list) else b[k] for k in b if k in ("pos", "vel", "xy")}
for test, act, at in [("F12", "target", 7.0), ("F12", "idle", 7.0), ("F11", "idle", 6.4), ("F10", "move", 8.0), ("F9", "remove", 7.0), ("F17", "idle", 9.0), ("F12", "stop", 7.3), ("F14", "leave", 6.0)]:
    name = f"cut2-{test}-{act}"; print("=====", name, flush=True)
    try:
        c.command({"type": "sim", "action": "place", "xy": [0, 0]}); mark = len(c.trials)
        c.command({"type": "mode", "mode": "balance", "test": test, "seed": 2, "record": name}, until=lambda: st(c)["mode"] == "balance", timeout=60, stir=True)
        c.wait_for(lambda f: ((f["host"].get("recording") or {}).get("t") or 0) >= at or f["host"]["mode"] != "balance", 120)
        try:
            if act == "target": c.command({"type": "target", "x": 30, "y": 0}); print("target TAKEN")
        except Refused as e: print("refused:", e); c.command({"type": "mode", "mode": "idle"})
        if act == "idle": c.command({"type": "mode", "mode": "idle"})
        if act == "move": 
            try: c.move([0, 0, 32.5, 0, 0, 0]); print("move TAKEN")
            except (Refused, TimeoutError) as e: print("move:", str(e)[:200])
        if act == "remove":
            c.command({"type": "sim", "action": "remove"}); time.sleep(1.5); c.command({"type": "sim", "action": "place", "xy": [-60, 20]})
        if act == "stop": c.power("stop", timeout=20)
        if act == "leave": c.close(); c = new()
        c.wait_for(lambda f: f["host"]["mode"] != "balance", 120); time.sleep(3)
        if act != "leave": c.wait_until(lambda: len(c.trials) > mark, 10)
        t = c.trials[-1] if len(c.trials) > mark and act != "leave" else {}
        print("word:", t.get("ended"), t.get("ok"), (t.get("test") or {}).get("said")); f = c._frame
        print("mode", f["host"]["mode"], "power", f["host"]["power"].get("state"), f["host"]["power"].get("fault"), "ball", json.dumps((f.get("sim") or {}).get("ball"))[:200], flush=True)
        if act in ("stop",): c.power("enable", timeout=20)
        if act == "leave": c.claim(timeout=20)
    except Exception as e: print("ERR", type(e).__name__, str(e)[:300], flush=True); time.sleep(3)
c.close()
