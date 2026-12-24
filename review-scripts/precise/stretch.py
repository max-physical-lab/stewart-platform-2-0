"""A path whose changes take as long as the plate's tilt rate needs (lab)."""
from dataclasses import replace
import numpy as np
def most(p, a, b):
    t = np.arange(max(a, 0.0), min(b, p.duration), 2e-3); r = p.at(t)[2]
    return float(np.hypot(*np.gradient(r, 2e-3, axis=0)[1:-1].T).max())
def given(p, rate):
    """`p`, each change as long as it takes to ask no more than `rate` mm/s³ of the tilt, up to the room its neighbours leave"""
    q = p
    for i, c in enumerate(p.changes):
        ats = [0.0] + [x.at for x in p.changes] + [p.duration]; room = min(ats[i + 1] - ats[i], ats[i + 2] - ats[i + 1]); over = c.over
        while most(q, c.at - over / 2, c.at + over / 2) > rate and over * 1.05 < room:
            over *= 1.05; q = replace(q, changes=(*q.changes[:i], replace(c, over=over), *q.changes[i + 1:]))
    return q
if __name__ == "__main__":
    from control.balltests import program
    for n in range(7, 14):
        p = program(f"F{n}", 0).path
        if not p.changes: print(f"F{n}", "steady", round(most(p, 4, 9))); continue
        c = p.changes[0]; line = [f"F{n} over {c.over} asks {most(p, c.at - c.over/2, c.at + c.over/2):.0f}"]
        for rate in (5000., 6000., 7000.):
            q = given(p, rate); t = np.arange(3, p.duration - 3, 2e-3); d = np.hypot(*(q.at(t)[0] - p.at(t)[0]).T)
            line.append(f"{rate:.0f}: over {[round(x.over, 2) for x in q.changes][:4]} asks {most(q, 3, p.duration - 3):.0f} off {d.max():.1f} rms {np.sqrt((d**2).mean()):.1f}")
        print(" | ".join(line))
