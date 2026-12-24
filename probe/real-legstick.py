"""REAL (#341): how often does an Enable leave a drive that cannot turn freely, and where does it stick?
N times: release, Enable, one slow stroke of the plate's height and back (every crank 0.9 deg = two electrical turns of its motor). Height only: a ball stays where it lies.
Run it from a checkout of the deployed version:   uv run python <this file> [N=200: about 7 min] [hub=real]
Only the client's verbs: power enable, power release, move. All of it within 6 mm of the home height.
One line per Enable: each leg's largest distance behind its target (crank deg), and for a leg over 0.35 deg where it stood at that moment, as its place in half an
electrical turn (0.225 deg of crank; 0..1). A leg that sticks without a fault gets 6 more strokes. A follow fault: the board's own record is waited for, then
`power enable` (it enables only that leg again), and the same strokes again on that new Enable. Any other fault, or the 8th follow fault: it ends and leaves the machine held."""
import json, os, re, sys, time

import numpy as np

sys.path.insert(0, os.getcwd())
from host.client.cli import hub_url
from host.client.api import Client, Refused

N = int(sys.argv[1]) if len(sys.argv) > 1 else 200
HUB = sys.argv[2] if len(sys.argv) > 2 else "real"
HALF = 0.225  # crank deg: half an electrical turn of the motor (3.6 deg of 1.8-deg stepper) behind the 16:1 gear
STROKE = 2.4  # mm: 0.9 deg of crank at home (0.375 deg/mm)
REST = 0.15  # mm: the height of each release moves on by this, 8 of them = one electrical turn, so the rotors are let go at 8 different places
T_WANT = 0.4  # s a stroke takes: about 4 deg/s of crank at its fastest, the speed at which the legs stuck
STICK = 0.35  # crank deg behind its target: a sound leg starts within 0.17 (measured 12-20), the six bad ones stood at 0.6 to 11
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "recordings", f"legstick-{re.sub(r"[^a-z0-9]+", "-", HUB)}-{time.strftime('%m%d-%H%M%S')}.jsonl")

c = Client(hub_url(HUB), who="agent0: does an Enable leave a leg that sticks (#341)")
os.makedirs(os.path.dirname(OUT), exist_ok=True)
out = open(OUT, "a")


def host():
    return c.frame(fresh=True)["host"]


def stroke(z, speed):
    """One move to height z; (largest |lag| per leg, crank deg read there, the move's fault or None)."""
    seen = []
    try:
        plan = c.move([0.0, 0.0, z, *LEVEL, 0.0], speed)
    except Refused:
        h = host()
        if h["power"]["state"] == "on":
            raise
        return np.degrees(np.array(h["qTarget"]) - np.array(h["q"])), np.degrees(h["q"]), h["power"]["fault"] or h["power"]["state"]  # (it faulted between two strokes)
    end = time.monotonic() + plan["T"] + 3.0
    began = False
    while time.monotonic() < end:
        h = c.frame(fresh=True)["host"]
        seen.append((np.degrees(h["qTarget"]), np.degrees(h["q"])))
        began = began or h["move"] is not None
        if h["power"]["state"] != "on" or (h["move"] is None and (began or len(seen) > 8)):
            break
    late = time.monotonic() + 0.6
    while abs(seen[-1][0] - seen[-1][1]).max() > STICK and time.monotonic() < late and host()["power"]["state"] == "on":
        pass  # (a leg stands away from its target: the board says within 0.3 s whether it follows)
    tq, q = (np.array(x) for x in zip(*seen))
    lag = tq - q
    at = np.abs(lag).argmax(axis=0)
    legs = np.arange(6)
    h = host()
    return lag[at, legs], q[at, legs], (h["power"]["fault"] or h["power"]["state"]) if h["power"]["state"] != "on" else None


def tell(k, what, z, lag, q, fault):
    bad = [i for i in range(6) if abs(lag[i]) > STICK]
    out.write(json.dumps({"k": k, "what": what, "t": time.time(), "z": round(z, 3), "lag": np.round(lag, 3).tolist(), "read": np.round(q, 4).tolist(), "fault": fault}) + "\n")
    out.flush()
    if bad or fault or not what.startswith("enable"):
        where = "; ".join(f"leg {i} {lag[i]:+.2f} behind, read {q[i]:+.3f}, place {(q[i] / HALF) % 1:.2f}" for i in bad)
        print(f"{k:3d} {what:9s} z {z:6.2f}  {where or 'all six follow'}{'  FAULT ' + fault[:150] if fault else ''}", flush=True)
    return bad


def pair(k, what, z, speed):
    """Up and back; the worse of the two per leg."""
    a = stroke(z + STROKE, speed)
    tell(k, what + " up", z, *a)
    if a[2]:
        return a
    b = stroke(z, speed)
    tell(k, what + " dn", z, *b)
    w = np.abs(b[0]) > np.abs(a[0])
    return np.where(w, b[0], a[0]), np.where(w, b[1], a[1]), b[2]


def on():
    if host()["power"]["state"] != "on":
        c.power("enable", 15.0)


level = (c.hello_msg.get("level") or {}).get("rp") or [0.0, 0.0]
LEVEL = [float(x) if x is not None else 0.0 for x in level]
Z0 = 33.5
c.claim()
faults = hangs = done = 0
t0 = time.monotonic()
try:
    on()
    c.finish_move(c.move([0.0, 0.0, Z0, *LEVEL, 0.0], 0.3), [0.0, 0.0, Z0, *LEVEL, 0.0])
    plans = {s: c.move([0.0, 0.0, Z0 + STROKE, *LEVEL, 0.0], s, dry=True)["T"] for s in (0.6, 0.4, 0.2, 0.1, 0.05, 0.02)}
    speed = min(plans, key=lambda s: abs(plans[s] - T_WANT))
    print(f"stroke {STROKE} mm in {plans[speed]:.2f} s at speed {speed} (of {plans}); level {LEVEL}; record {OUT}", flush=True)
    top = np.zeros(6)
    for k in range(N):
        z = Z0 + REST * (k % 8)
        c.power("release")
        if not c.wait("off", 5.0):
            raise SystemExit(f"not off after a release: {host()['power']}")
        c.power("enable", 15.0)
        time.sleep(0.15)
        lag, q, fault = pair(k, "enable", z, speed)
        done += 1
        if not fault and np.abs(lag).max() <= STICK:
            top = np.maximum(top, np.abs(lag))
            if k % 10 == 9:
                print(f"{k:3d} ok so far; the sound legs' largest lag {np.round(top, 2).tolist()}, {time.monotonic() - t0:.0f} s", flush=True)
            continue
        hangs += 1
        for r in range(6):
            if fault:
                break
            lag, q, fault = pair(k, f"more{r}", z + 0.3 * r, speed)
        if fault:
            faults += 1
            if "does not follow F5" not in fault or faults >= 8:
                raise SystemExit(f"ends here, machine held: {fault}")
            time.sleep(2.5)  # the board's record of the drive's registers (follow_diag in the link log) is out within a second
            print(f"    full text: {host()['power']['fault']}", flush=True)
            c.power("enable", 15.0)
            time.sleep(0.15)
            for r in range(3):
                lag, q, fault = pair(k, f"after{r}", z + 0.3 * r, speed)
                if fault:
                    raise SystemExit(f"it does not follow after the recovery Enable either, machine held: {fault}")
except Refused as e:
    print(f"refused: {e}", flush=True)
finally:
    print(f"{done} Enables in {time.monotonic() - t0:.0f} s: {hangs} left a leg that sticks, {faults} of them faulted; now {host()['power']['state']}; record {OUT}", flush=True)
    c.close()
