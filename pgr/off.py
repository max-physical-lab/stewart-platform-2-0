"""A. Does the added tilt come off: a ball held on its run-up till the plate leans, then taken away / the test ended / both / the ball back at rest free.
B. A push told that was none: the ball stops on its run-up while the camera misses it for `gap` s. off.py"""
import numpy as np
from bench import B, tilt, RAIL
from control.balltests import program
from host.base.balljudge import judge, said
print("A. tilt told at the event, the most after it, s until it is under 0.2 deg for good (6 s watched)")
for test in ("H1", "H6"):
    for s in (0.5, 1.5):
        for do in ("taken away", "end", "taken away and end", "ended while still held", "freed"):
            b = B(late=0.04); b.to_run_up(test, 1); b.hand = True; b.run(s)
            lean = b.rows[-1][-1]; t0 = b.t; at = tilt(float(np.hypot(*b.law.a)))
            b.hand = "held" in do
            if "taken" in do: b.blind = True; b.p = np.array([-90.0, 0.0])
            if "end" in do: b.bal.end()
            if do == "freed": b.bal.play = None
            b.run(9.0 if "end" in do else 6.0)
            r = b.arr; r = r[r[:, 0] >= t0]; d = np.array([tilt(x) for x in np.hypot(r[:, 5], r[:, 6])])
            over = np.where(d > 0.2)[0]
            print(f"  {test} held {s} s, lean {lean:.0f} mm/s2, {do:22s}: {at:5.1f} deg, most {d.max():5.1f}, under 0.2 deg after {r[over[-1], 0] - t0 if len(over) else 0:.2f} s, last {d[-1]:.2f}; way {b.law.way}, levelled {b.bal.levelled}")
if len(__import__("sys").argv) > 1: raise SystemExit
print("B. H runs whose first ball stops dead at `at` s of the first run-up, unseen for `gap` s from then, held for as long, and then rolls again")
for test in ("H1", "H3", "H4", "H5", "H6"):
    for at in (0.15, 0.3, 0.45):
        for gap in (0.2, 0.3, 0.45):
            b = B(late=0.04); b.to_run_up(test, 1); b.run(at)
            if not getattr(b.law.way, "thrown", False): continue
            b.hand = b.blind = True; b.run(gap); b.blind = False; where = float(np.hypot(*b.p)); b.run(0.05); b.hand = False
            t0 = b.told[0][1]; seen = []
            b.run(t0 + 24.0 - b.t)
            r = b.arr; blind = [(t0, 0)]
            p = program(test, 1); told = [(x[1] - t0, x[2], x[3]) for x in b.told if x[0] == "push"]
            v = judge(p, np.column_stack([r[:, 0] - t0, r[:, 1:3]]), p.secs, pushed=told)
            first = [x for x in told if x[0] < 6.0]
            print(f"  {test} stops after {at} s, unseen {gap} s, {where:.0f} mm from the centre: push 1 {'told at %.2f' % first[0][0] if first else 'not made'}; {said(v)[:150]} {v['pushes'][:1]}")
