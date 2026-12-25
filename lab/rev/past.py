"""How far past its target a ball goes that the push lets loose: sampled balls, the plate leaning 0 to 3 degrees either way, near and far."""
import sys; import round2 as z; import cases as c
from loop import *
l = law(); print("omega %.0f 1/s, w_cap %.0f, a_cap %.0f, 2/omega %.4f s" % (l.omega, l.w_cap, l.a_cap, 2 / l.omega))
c.BALL = [f"tennis{i}" for i in range(8)] + ["golf", "pingpong"] + [f"rand{i}" for i in range(60)]
for a, b in ((12, 0), (20, 0), (70, 85), (75, 100)):
    for d in (-3, 0, 3): z.table(f"laid at {a}, target {b}, leans {d} deg", z.move(a, b, lean=(G * math.sin(math.radians(d)) / 1.55, 0.0)))
