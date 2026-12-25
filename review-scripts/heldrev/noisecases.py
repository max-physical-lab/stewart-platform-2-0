import sys; import cases as c
from loop import *
from more import rises, spot, hit
from odd import mk
c.BALL = [f"tennis{i}" for i in range(8)] + ["golf", "pingpong"] * 2 + [f"rand{i}" for i in range(20)]
for s1 in (0.6, 1.0, 1.5, 3.0): c.case(f"sigma 0.15, at once {s1}, moves", rises(s1, moves=True)); c.case(f"sigma 0.15, at once {s1}, rest", rises(s1))
for sh, run in ((0.05, 3), (0.15, 3)): c.case(f"{100*sh:.0f} % find a spot, {run} in a row", spot(sh, run))
for mm, sh in ((3, .1), (8, .1), (20, .1), (8, .2), (20, .2)): c.case(f"{100*sh:.0f} % of frames, at random, off {mm} mm", mk(mm, share=sh))
c.case("odd", c.odd); c.case("odd3", c.odd3)
for v in (100, 300): c.case(f"hit at {v}, lies", hit(v, True)); c.case(f"hit at {v}, on its way", hit(v, False))
