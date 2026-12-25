import sys; import cases as c
from loop import *
c.BALL = [f"tennis{i}" for i in range(8)] + ["golf", "pingpong"] + [f"rand{i}" for i in range(40)]
def table(name, f):
    rows = [(b, *f(b, i)) for i, b in enumerate(c.BALL)]
    grp = {"tennis": rows[:8], "golf/pp": rows[8:10], "rand": rows[10:]}
    print(f"{'new ' if NEW else 'main'} {name:44s} " + " | ".join(f"{g}: rail {sum(r[1] > 0 for r in rr):2d}, not there {sum(r[2] > 10 for r in rr):2d} of {len(rr):2d}, past worst {max(r[3] for r in rr):5.1f}" for g, rr in grp.items()), flush=True)
    return rows
def move(a, b, lean=(100.0, -60.0), secs=6.0):
    """a ball laid at a mm, then the target b mm out along x"""
    def f(ball, i):
        r = Run(ball, i, at=(a, 0.0), lean=lean); r.law.set_target([b, 0]); r.run(secs); q = r.a(); e = q[q[:,0] > secs - 0.5]; s = 1 if b >= a else -1
        return r.rails, float(np.hypot(e[:,1]-b, e[:,2]).max()), float(max(0, (s*(q[:,1]-b)).max()))
    return f
if __name__ == "__main__":
    for a, b in ((12, 0), (16, 0), (20, 0), (40, 0), (0, 80), (60, 85), (70, 90), (-70, 90)): table(f"laid at {a}, target {b} mm", move(a, b))
    for a, b in ((20, 0), (60, 0), (60, 85)): table(f"laid at {a}, target {b}, leans 3 deg against", move(a, b, lean=((1 if b < a else -1) * G * math.sin(math.radians(3)) / 1.55, 0.0)))
