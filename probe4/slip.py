"""#341: the largest crank acceleration of a leg with one phase only, in the check stroke of an Enable and in the first motion after an Enable on the firmware without it.
usage: uv run --frozen python -m probe4.slip KIND POSE LEGS [K/N [PLACES]]     KIND stroke | park-home | tilt | tilt-fast | slow-home ; LEGS e.g. 04 ; PLACES of the dead spot each (8)
The plant's cranks (the shaft over 16) every plant step; a over 1 ms as reader 1 took it, and over 10 ms as the real machine's reads allow. From the Enable to 0.5 s after the end."""
import json, sys
from concurrent.futures import ProcessPoolExecutor
import numpy as np

POSES = {"home": [0, 0, 32.2, 0, 0, 0], "park": [0, 0, 135.0, 0, 0, 0]}
RATE = 800


def one(a):
    kind, pose, leg, x, prof = a
    from core.paths import ASSETS
    from host.base.rigdata import WAY_SPEED
    from host.emu.cmachine import CMachine
    from host.rules.dynamics import Dynamics
    from host.rules.plan import budget, plan_move
    from kin.crank import CrankIK
    rig = json.loads((ASSETS / "rig.json").read_text())
    m = CMachine(ball=None, seed=1); m.boot(); p = m.plant; ik = CrankIK(rig); dv = p.drives
    at = np.array(POSES[pose])
    def host_q(P): return ik.solve(P, p.q0) - p.q0 + m.err
    def go(until, q=None):
        nxt = p.t
        while p.t < until:
            if q is not None and p.t >= nxt: m.send(q(p.t)); nxt += 1 / RATE
            m.step()
    t0, T = p.t, 3.4
    f = lambda u: u * u * u * (10 - 15 * u + 6 * u * u)
    go(t0 + T + 0.3, lambda t: host_q(at * f(min(1.0, (t - t0) / T))))
    assert m.status().state == "on", m.status()
    m.power("release"); go(p.t + 1.5)
    if x is not None: dv[leg].phase_next = dv[leg].theta + x * np.pi / 50
    m.app.prove(kind == "stroke")
    V, Q, E, S, G = [], [], [], [], []
    m.power("enable"); t0 = p.t
    plan = tm = end = held = None
    k = 0; nxt = 0.0
    while p.t < t0 + 14.0:
        if kind != "stroke" and plan is None and m.status().state == "on" and p.t > t0 + 0.4:
            dyn = Dynamics(rig); here = p.pose().copy()
            to, speed = {"park-home": ([0, 0, 32.2, 0, 0, 0], WAY_SPEED), "slow-home": ([0, 0, 32.2, 0, 0, 0], 0.05), "tilt": ([0, 0, at[2], 2.0, 0, 0], WAY_SPEED), "tilt-fast": ([0, 0, at[2], 2.0, 0, 0], 0.6), "tilt4": ([0, 0, at[2], 4.0, 0, 0], 0.6)}[kind]
            frm = at.astype(float); q_off = held - host_q(frm)  # (it settled a little after the Release: the move starts from where the legs are, and that goes away on the way)
            plan = plan_move(dyn, budget(dyn, RATE), frm, np.array(to, float), speed); tm = p.t; nxt = p.t; end = tm + plan.T + 0.5
        if plan is None and kind != "stroke" and p.t >= nxt and m.status().state == "on":  # the host speaks from `on` (a silence would hold the board until a MOTION)
            held = m.status().q.copy() if held is None else held; m.send(held); nxt = p.t + 1 / RATE
        if plan is not None and p.t >= nxt and m.status().state == "on":
            u = min(1.0, (p.t - tm) / plan.T); m.send(host_q(plan(min(p.t - tm, plan.T))) + q_off * (1 - f(u))); nxt += 1 / RATE
        m.step(); k += 1
        if k % 10: continue
        q, v = p.cranks(); st = m.status() if k % 100 == 0 else None
        V.append(np.degrees(v)); Q.append(np.degrees(q)); E.append([np.degrees(d.read_err()) / 16 for d in dv]); G.append(dv[leg].enabled)
        if st is not None: S.append((p.t - t0, st.state, st.fault))
        if k % 2000 == 0: m.app.up_bytes()
        if st is not None and st.state in ("on", "fault") and end is None and (kind == "stroke" or st.state == "fault"): end = p.t + 0.5
        if st is not None and st.state == "fault" and end is not None and plan is not None: end = min(end, p.t + 0.5); 
        if end is not None and p.t > end: break
    V, E = np.array(V), np.array(E); h = 10 * p._dt; w = round(0.01 / h)
    if prof: np.savez_compressed(prof, V=V, Q=np.array(Q), E=E, G=np.array(G), h=h)
    a1 = np.abs(np.diff(V, axis=0)) / h; a10 = np.abs(V[w:] - V[:-w]) / (w * h)
    i = int(a1[:, leg].argmax()); others = np.delete(a1, leg, 1).max(); o10 = np.delete(a10, leg, 1).max()
    st = m.status()
    return kind, pose, leg, x, a1[:, leg].max(), a10[:, leg].max(), others, o10, i * h, abs(E[i, leg]), np.abs(E[:, leg]).max(), (st.fault or st.state)[:70]


if __name__ == "__main__":
    kinds, pose, legs = sys.argv[1].split(","), sys.argv[2], [int(c) for c in sys.argv[3]]
    a5 = sys.argv[5] if len(sys.argv) > 5 else "8"  # a count, or LO:HI:STEP
    places = [None] + [i / int(a5) for i in range(int(a5))] if ":" not in a5 else np.round(np.arange(*(float(c) for c in a5.split(":"))), 4).tolist()
    jobs = [(k, pose, leg, x, None) for k in kinds for leg in legs for x in places]
    i, n = (int(c) for c in (sys.argv[4] if len(sys.argv) > 4 else "0/1").split("/"))
    with ProcessPoolExecutor(4) as ex:
        R = []
        for r in ex.map(one, jobs[i::n]):
            R.append(r); print("%-9s %-4s leg %d place %-5s | a over 1 ms %6.0f, over 10 ms %6.0f, other legs %6.0f, %6.0f deg/s2 | at %.3f s with %.2f deg behind (most %.2f) | %s" % r, flush=True)
    for k in kinds:
        for leg in legs:
            g = [r for r in R if r[0] == k and r[2] == leg and r[3] is not None]
            if g: b = max(g, key=lambda r: r[4]); print(f"WORST {k} {pose} leg {leg}: {b[4]:.0f} over 1 ms (place {b[3]}), {max(r[5] for r in g):.0f} over 10 ms; the other legs {max(r[6] for r in g):.0f}, {max(r[7] for r in g):.0f}", flush=True)
