"""Reader 1: the Enable's check stroke on the emulated machine (the board's C core, the drives' model, the MuJoCo plant), one Enable a run.
usage: uv run --frozen python -m read1.phys GROUP
Per run: how the Enable ended and when, how often a leg was let go and for how long, the largest lag of any leg (target - shaft, crank deg), the largest crank acceleration
(deg/s^2 over 1 ms), how far the cranks and the plate went, and where the plate is in the end against where it was."""
import json, sys
from concurrent.futures import ProcessPoolExecutor
import numpy as np

POSES = {"p0": [0, 0, 0, 0, 0, 0], "home": [0, 0, 32.2, 0, 0, 0], "park": [0, 0, 135, 0, 0, 0], "lean": [10, -8, 60, 8, -9, 10], "low": [0, 0, -14, 0, 0, 0], "yaw": [0, 0, 50, 0, 0, 24]}


def one(a):
    from core.paths import ASSETS
    from host.emu.cmachine import CMachine
    from kin.crank import CrankIK, pose_rotation
    tag, pose, kw = a
    m = CMachine(ball=None, seed=kw.get("seed", 1))
    if "zero" in kw: m.set_zero(np.radians(kw["zero"]))
    m.boot()
    p = m.plant
    ik = CrankIK(json.loads((ASSETS / "rig.json").read_text()))
    to = np.array(POSES[pose], float)
    def host_q(x): return ik.solve(x, p.q0) - p.q0 + m.err
    def go(until, q=None):
        nxt = p.t
        while p.t < until:
            if q is not None and p.t >= nxt: m.send(q(p.t)); nxt += 1.25e-3
            m.step()
    try:
        t0, T = p.t, max(1.0, np.abs(to).max() / 40)
        s = lambda t: min(1.0, (t - t0) / T); f = lambda u: u * u * u * (10 - 15 * u + 6 * u * u)
        go(t0 + T + 0.3, lambda t: host_q(to * f(s(t))))
        if m.status().state != "on": return f"{tag:46s} never reached the pose: {m.status().state} {m.status().fault}"
        if kw.get("fault_first"):  # left by a fault, held: the drives on, then Release
            m.power("inject"); go(p.t + 0.3)
        m.power("release"); go(p.t + kw.get("off", 1.5))
    except Exception as e: return f"{tag:46s} setup: {type(e).__name__} {str(e)[:120]}"
    W = np.array(kw.get("wrench", [0] * 6), float); hz = kw.get("hz", 0); p.wrench[:] = W if not hz else 0
    go(p.t + kw.get("press", 0.3))
    leg = kw.get("leg", 4); dv = p.drives; links = m.world.p.drives
    if "phase" in kw: dv[leg].phase_next = dv[leg].theta + kw["phase"] * np.pi / 50
    if "one" in kw: links[leg].one_phase = kw["one"]
    q0, _ = p.cranks(); P0 = p.pose().copy(); st = m.status()
    try: m.power("enable")
    except Exception as e: return f"{tag:46s} Enable refused: {str(e)[:150]}"
    t0 = p.t; v1 = None; amax = np.zeros(6); far = np.zeros(6); lag = np.zeros(6); L = 0.0; H = 0.0; off = np.zeros(6); sagT = 0.0; k = 0; ends = None; act = list(kw.get("at", [])); low = 0.0; ref0 = [d.refused for d in dv]; stroke0 = None; gone = np.zeros(6, bool); offpose = None; sag = 0.0; sagz = 0.0
    R0 = pose_rotation(*np.radians(P0[3:6]))
    while p.t < t0 + kw.get("cap", 14.0):
        if hz: p.wrench[:] = W * np.sin(2 * np.pi * hz * (p.t - t0))
        if act and p.t >= t0 + act[0][0]:
            _, what, *arg = act.pop(0)
            try:
                if what == "power": m.power(arg[0])
                elif what == "supply": m.motor_power(arg[0])
                elif what == "set": setattr(links[arg[0]], arg[1], arg[2])
                elif what == "act": getattr(links[arg[0]], arg[1])()
                elif what == "wrench": p.wrench[:] = arg[0]
            except Exception as e: ends = (ends or "") + f" [{what} {arg}: {str(e)[:70]}]"
        m.step(); k += 1
        if k % 10: continue
        q, v = p.cranks()
        on = np.array([d.enabled for d in dv])
        if v1 is not None: amax = np.maximum(amax, np.abs(v - v1) / (10 * p._dt))
        v1 = v; far = np.maximum(far, np.abs(q - q0)); off += ~on * 10 * p._dt
        lag = np.maximum(lag, np.where(on, [abs(d.read_err()) / 16 for d in dv], 0)) if p.t > t0 + 0.12 else lag
        P = p.pose(); tilt = np.degrees(np.arccos(np.clip(np.trace(R0.T @ pose_rotation(*np.radians(P[3:6]))) / 2 - 0.5, -1, 1)))
        L = max(L, tilt); H = max(H, np.abs(P[:3] - P0[:3]).max())
        if p.t > t0 + 0.12 and (~on).any():
            if offpose is None: offpose = P.copy()
            sag = max(sag, np.degrees(np.arccos(np.clip(np.trace(pose_rotation(*np.radians(offpose[3:6])).T @ pose_rotation(*np.radians(P[3:6]))) / 2 - 0.5, -1, 1)))); sagz = max(sagz, np.abs(P[:3] - offpose[:3]).max())
        elif on.all(): offpose = None
        s = m.status()
        if s.state != "enabling" and not act and stroke0 is None: stroke0 = p.t; ends = (ends or "") + f" {s.state} at {p.t-t0:.2f} s"
        if stroke0 and p.t > stroke0 + kw.get("after", 0.5): break
        if k % 200 == 0: m.app.up_bytes()
    s = m.status(); P = p.pose(); d = np.degrees
    return (f"{tag:46s}{ends or ' still enabling'}; let go {np.round(off,2).tolist()} s (then moved {sag:.2f} deg, {sagz:.2f} mm); lag {d(lag).max():.3f} (leg {int(lag.argmax())}); accel {d(amax).max():.0f} (leg {int(amax.argmax())});"
            f" crank {d(far).max():.2f} plate {H:.2f} mm {L:.2f} deg; end {np.abs(P[:3]-P0[:3]).max():.2f} mm; F3 0 refused {sum(x.refused for x in dv)-sum(ref0)}; {''.join('x-'[x=='on'] for x in s.drives)} {(s.fault or '')[:150]}")


def group(g):
    r = []
    if g == "poses":
        for p in POSES: r += [(f"{p} sound", p, {}), (f"{p} leg 4 one phase once", p, {"one": 1})]
        for p in ("home", "park", "p0"):
            for e in (17.0, -17.0, 22.5, -22.5): r.append((f"{p} leg 2 zero {e:+} deg", p, {"zero": [0, 0, e, 0, 0, 0]}))
        r.append(("home after a fault", "home", {"fault_first": 1}))
    if g == "phase":
        for p in ("home", "park", "lean"):
            for leg in (0, 4):
                for x in range(8): r.append((f"{p} leg {leg} one phase, place {x/8:.3f}", p, {"leg": leg, "phase": x / 8}))
    if g == "hand":
        for p in ("home", "park"):
            for f in (10, 20, 40, 60, 80, 120): r.append((f"{p} pressed down {f} N", p, {"wrench": [0, 0, -f, 0, 0, 0]}))
            for f in (2, 4, 6, 10): r.append((f"{p} tilting moment {f} Nm", p, {"wrench": [0, 0, 0, f, 0, 0]}))
            for f in (20, 40): r.append((f"{p} pushed sideways {f} N", p, {"wrench": [f, 0, 0, 0, 0, 0]}))
            for f in (20, 40): r.append((f"{p} shaken {f} N at 2 Hz", p, {"wrench": [f / 2, 0, -f, 0, 0, 0], "hz": 2}))
            r.append((f"{p} one phase, pressed 20 N", p, {"one": 1, "wrench": [0, 0, -20, 0, 0, 0]}))
            r.append((f"{p} one phase, moment 2 Nm", p, {"one": 1, "wrench": [0, 0, 0, 2, 0, 0]}))
    if g == "events":
        for p in ("home", "park"):
            for t in (0.4, 0.9, 1.3):
                r += [(f"{p} leg 2 mute at {t}", p, {"at": [(t, "set", 2, "mute", True)]}), (f"{p} leg 2 mute {t} for 0.12 s", p, {"at": [(t, "set", 2, "mute", True), (t + 0.12, "set", 2, "mute", False)]}),
                      (f"{p} leg 2 loses its enable at {t}", p, {"at": [(t, "act", 2, "lose_enable")]}), (f"{p} leg 2 trips at {t}", p, {"at": [(t, "act", 2, "trip")]}), (f"{p} leg 2 deaf to F5 at {t}", p, {"at": [(t, "set", 2, "frozen_f5", True)]}),
                      (f"{p} Stop at {t}, Enable 0.5 later", p, {"at": [(t, "power", "stop"), (t + 0.5, "power", "enable")]}), (f"{p} second Enable at {t}", p, {"at": [(t, "power", "enable")]}), (f"{p} Release at {t}", p, {"at": [(t, "power", "release")]}),
                      (f"{p} motor supply off at {t}", p, {"at": [(t, "supply", 0)], "after": 1.0})]
            for t in (0.72, 0.76, 0.80, 0.84, 0.88): r.append((f"{p} leg 4 one phase, Stop at {t}", p, {"one": 1, "at": [(t, "power", "stop")], "after": 2.0}))
            r.append((f"{p} leg 4 one phase for ever", p, {"one": 99, "after": 1.5}))
    return r


if __name__ == "__main__":
    for g in sys.argv[1:]:
        print("=", g, flush=True)
        with ProcessPoolExecutor(4) as ex:
            for x in ex.map(one, group(g)): print(x, flush=True)
