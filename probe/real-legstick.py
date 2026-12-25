"""REAL (#341): how often does an Enable leave a drive that cannot turn freely, where does it stick, and does enabling that leg alone again cure it?
N times: release, Enable, one slow stroke of the plate's height and back (every crank 1.0 deg = two electrical turns of its motor). Height only: a ball stays where it lies.
The stroke is the one the board is to make by itself at each Enable (firmware/g474/core/fw_prove.c): the same way, time and limit.
Run it from a checkout of the deployed version:   uv run python <this file> [N=600: about 30 min] [hub=real]
How to read it, fixed before it runs: n legs that stuck were enabled again alone, m of them then followed. n >= 3 and m = n: enabling the leg alone cures it. Any that did
not follow: it does not. n of 0 to 2 with none that failed: no answer yet, not a pass.
It ends at n = 3, at the 8th Enable that leaves a leg that sticks, or after N. At 1 in 60, 200 Enables show none at all in 3.5 % of all runs and at most one in 15 %; 600 show
none in 0.004 %. So "no leg stuck" says something after 600, not after 200.
Only on a firmware WITHOUT the check stroke: with it the board cures such a leg inside the Enable and this counts nothing. An Enable that stays `enabling` for more
than 1 s is such a firmware: it ends there.
Only the client's verbs: power enable, power release, move. All of it within 6 mm of the home height.
One line per Enable: each leg's largest distance behind its target (crank deg), and for a leg over 0.30 deg where it stood at that moment, as its place in half an
electrical turn (0.225 deg of crank; 0..1). A leg that sticks without a fault gets 6 more strokes: does it come free by itself? A follow fault: the board's own record is
waited for, then `power enable` (it takes F3 0, F3 1 to the leg the fault names, and to no other), and the same strokes again: does it follow now?
A leg that sticks with no fault cannot be enabled alone (no client verb does it): the next Enable, all six off and on, is what is seen of it.
At the end one line per leg that stuck: its place, whether it followed after it alone was enabled again, or else after the next Enable of all six. The same as rows `hang`
in the record. And each leg's largest distance behind in the strokes in which all six followed: what the board's limit of 0.30 deg has to stay above.
Any other fault, or a leg that does not follow after its own Enable either: it ends and leaves the machine held."""
import json, os, re, subprocess, sys, time

import numpy as np

sys.path.insert(0, os.getcwd())
from host.client.cli import hub_url
from host.client.api import Client, Refused

N = int(sys.argv[1]) if len(sys.argv) > 1 else 600
HUB = sys.argv[2] if len(sys.argv) > 2 else "real"
TRIED = 3  # legs that stuck and were enabled again alone: then it has its answer and ends
ENOUGH = 8  # Enables that left a leg that sticks: then it ends without one
HALF = 0.225  # crank deg: half an electrical turn of the motor (3.6 deg of 1.8-deg stepper) behind the 16:1 gear
STROKE = 2.67  # mm: 1.0 deg of crank at home (0.375 deg/mm), FW_PROVE_DEG
REST = 0.15  # mm: the height of each release moves on by this, 8 of them = one electrical turn, so the rotors are let go at 8 different places
T_WANT = 0.9  # s a stroke takes: 2.1 deg/s of crank at its fastest, as in the board's stroke of FW_PROVE_T (the legs that stuck did so below 4)
STICK = 0.30  # crank deg behind its target, FW_PROVE_LAG: a sound leg starts within 0.17 (measured 12-20), the bad ones stood at 0.6 to 11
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


def place(deg):
    return round(float(deg / HALF) % 1, 2)


def tell(k, what, z, lag, q, fault):
    bad = [i for i in range(6) if abs(lag[i]) > STICK]
    out.write(json.dumps({"k": k, "what": what, "t": time.time(), "z": round(z, 3), "lag": np.round(lag, 3).tolist(), "read": np.round(q, 4).tolist(), "place": [place(x) for x in q], "fault": fault}) + "\n")
    out.flush()
    if bad or fault or not what.startswith("enable"):
        where = "; ".join(f"leg {i} {lag[i]:+.2f} behind, read {q[i]:+.3f}, place {place(q[i]):.2f}" for i in bad)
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


def stuck(k, lag, q, legs):
    """`legs`, behind in a stroke of Enable k, as a row of `found` each. `came_free`: it followed again with no Enable of its own; `cured`: after its own (None: it had none);
    `next_ok`: after the next one of all six (None: it had its own, or none came)."""
    rows = [{"k": k, "what": "hang", "leg": i, "lag": round(float(lag[i]), 3), "read": round(float(q[i]), 4), "place": place(q[i]), "came_free": None, "cured": None, "next_ok": None} for i in legs]
    found.extend(rows)
    return rows


def on():
    if host()["power"]["state"] != "on":
        c.power("enable", 15.0)


def enable_from_off():
    """Enable; the seconds the machine was `enabling`, by the frames' own clock."""
    c.wait_for(lambda f: f["power_can"]["enable"] != "moving", 15.0)  # (let go, the plate sinks: refused until it rests)
    at = {}

    def through():
        f = c._frame
        if f is not None:
            at.setdefault(f["host"]["power"]["state"], f["t"])
        return "on" in at or "fault" in at

    c.command({"type": "power", "action": "enable"}, through, 40.0)
    return at.get("on", at.get("fault")) - at["enabling"] if "enabling" in at else 0.0


level = (c.hello_msg.get("level") or {}).get("rp") or [0.0, 0.0]
LEVEL = [float(x) if x is not None else 0.0 for x in level]
Z0 = 33.5
c.claim()
faults = hangs = done = 0
top, longest = np.zeros(6), 0.0
version = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
found = []
t0 = time.monotonic()
try:
    on()
    c.finish_move(c.move([0.0, 0.0, Z0, *LEVEL, 0.0], 0.1), [0.0, 0.0, Z0, *LEVEL, 0.0])
    plans = {s: c.move([0.0, 0.0, Z0 + STROKE, *LEVEL, 0.0], s, dry=True)["T"] for s in (0.6, 0.4, 0.2, 0.1, 0.05, 0.02)}
    speed = min(plans, key=lambda s: abs(plans[s] - T_WANT))
    print(f"stroke {STROKE} mm in {plans[speed]:.2f} s at speed {speed} (of {plans}); level {LEVEL}; record {OUT}", flush=True)
    for k in range(N):
        z = Z0 + REST * (k % 8)
        c.power("release")
        if not c.wait("off", 5.0):
            raise SystemExit(f"not off after a release: {host()['power']}")
        longest = max(longest, enable_from_off())
        if longest > 1.0:
            raise SystemExit(f"the machine was `enabling` for {longest:.2f} s: a firmware with the check stroke, which cures such a leg by itself. Nothing is counted here")
        time.sleep(0.15)
        lag, q, fault = pair(k, "enable", z, speed)
        done += 1
        for h in found:
            if h["next_ok"] is None and h["cured"] is None:
                h["next_ok"] = bool(abs(lag[h["leg"]]) <= STICK)
        if not fault and np.abs(lag).max() <= STICK:
            top = np.maximum(top, np.abs(lag))
            if k % 10 == 9:
                print(f"{k:3d} ok so far; the sound legs' largest lag {np.round(top, 2).tolist()}, {time.monotonic() - t0:.0f} s", flush=True)
            continue
        hangs += 1
        rows = stuck(k, lag, q, [i for i in range(6) if abs(lag[i]) > STICK])
        for r in range(6):
            if fault:
                break
            lag, q, fault = pair(k, f"more{r}", z + 0.3 * r, speed)
            for h in rows:
                h["came_free"] = bool(abs(lag[h["leg"]]) <= STICK)
        if fault:
            faults += 1
            if "does not follow F5" not in fault:
                raise SystemExit(f"ends here, machine held: {fault}")
            time.sleep(2.5)  # the board's record of the drive's registers (follow_diag in the link log) is out within a second
            text = host()["power"]["fault"] or fault
            print(f"    full text: {text}", flush=True)
            named = {int(x) for x in re.findall(r"leg (\d): drive does not follow", text)}
            rows += stuck(k, lag, q, sorted(named - {h["leg"] for h in rows}))
            c.power("enable", 15.0)
            time.sleep(0.15)
            for r in range(3):
                lag, q, fault = pair(k, f"after{r}", z + 0.3 * r, speed)
                for h in rows:
                    if h["leg"] in named:
                        h["cured"] = h["cured"] is not False and bool(abs(lag[h["leg"]]) <= STICK)
                if fault:
                    raise SystemExit(f"it does not follow after the recovery Enable either, machine held: {fault}")
        if sum(h["cured"] is not None for h in found) >= TRIED or hangs >= ENOUGH:
            break
except Refused as e:
    print(f"refused: {e}", flush=True)
finally:
    for h in found:
        out.write(json.dumps(h) + "\n")
        free = {None: "", True: ", came free by itself in the strokes after it", False: ", still stuck in the strokes after it"}[h["came_free"]]
        after = {None: "", True: "; it followed after the next Enable of all six", False: "; it stuck after the next Enable of all six too"}[h["next_ok"]]
        cure = {None: "it alone was not enabled again" + after, True: "FOLLOWS after it alone was enabled again", False: "DOES NOT FOLLOW after it alone was enabled again"}[h["cured"]]
        print(f"    Enable {h['k']}: leg {h['leg']} {h['lag']:+.2f} behind at place {h['place']:.2f} of 0.225 deg{free}; {cure}", flush=True)
    alone = [h["cured"] for h in found if h["cured"] is not None]
    answer = "it DOES NOT cure it" if not all(alone) else "it cures it" if len(alone) >= TRIED else "no answer yet"
    print(f"ENABLED AGAIN ALONE: {len(alone)} legs that stuck, {sum(alone)} of them then followed: {answer}", flush=True)
    end = {"what": "end", "alone": len(alone), "alone_cured": sum(alone), "answer": answer, "enables": done, "hangs": hangs, "faults": faults, "top": np.round(top, 3).tolist(), "enabling_s": round(longest, 3), "checkout": version}
    out.write(json.dumps(end) + "\n")
    print(f"when all six followed, each leg was at most this far behind (deg): {np.round(top, 2).tolist()}; longest `enabling` {longest:.2f} s; checkout {version}", flush=True)
    print(f"{done} Enables in {time.monotonic() - t0:.0f} s: {hangs} left a leg that sticks, {faults} of them faulted; now {host()['power']['state']}; record {OUT}", flush=True)
    c.close()
