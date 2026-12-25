"""What goes wrong in turn; each line: worst over the seeds."""
import sys, time, numpy as np
from loop import *
def deg(a): return np.degrees(a * 1.55 / G)
def far(q, t0, t1, to=(0, 0)): 
    m = (q[:,0] >= t0) & (q[:,0] < t1); return float(np.hypot(q[m,1]-to[0], q[m,2]-to[1]).max())
BALL = [f"tennis{i}" for i in range(8)] + ["golf", "pingpong"] + [f"rand{i}" for i in range(14)]
out = {}
def case(name, f):
    rows = []
    for i, b in enumerate(BALL):
        rows.append((b, *f(b, i)))
    grp = {"tennis": rows[:8], "golf/pp": rows[8:10], "rand": rows[10:]}
    print(f"{'new ' if NEW else 'main'} {name:34s} " + " | ".join(f"{g}: rail runs {sum(r[1] > 0 for r in rr)}/{len(rr)}, worst {max(r[2] for r in rr):6.1f}, median {np.median([r[2] for r in rr]):5.1f}" for g, rr in grp.items()), flush=True)
def hand(b, i):      # a hand holds the ball 60 mm off its target for 3 s, then lets go
    r = Run(b, i, at=(60.0, 0.0)); r.held = lambda t: t < 3.0; r.run(8.0); q = r.a(); return r.rails, max(0, -q[q[:,0] > 3, 1].min())
def hand20(b, i):
    r = Run(b, i, at=(20.0, 0.0)); r.held = lambda t: t < 3.0; r.run(8.0); q = r.a(); return r.rails, max(0, -q[q[:,0] > 3, 1].min())
def start60(b, i):
    r = Run(b, i, at=(60.0, 0.0)).run(6.0); q = r.a(); return r.rails, max(0, -q[:, 1].min())
def start16(b, i):
    r = Run(b, i, at=(16.0, 0.0)).run(6.0); q = r.a(); return r.rails, max(0, -q[:, 1].min())
def flip(b, i):      # lies, pushed; the target jumps to the other side
    r = Run(b, i, at=(30.0, 0.0)).run(0.45); r.law.set_target([60, 0]); r.run(0.4); r.law.set_target([-20, 0]); r.run(6.0); q = r.a(); return r.rails, max(0, -20-q[:, 1].min())
def loss(b, i):      # the camera blind for 0.45 s while the ball is on its way
    r = Run(b, i, at=(60.0, 0.0)); r.blind = lambda t: 0.6 <= t < 1.05; r.run(6.0); return r.rails, far(r.a(), 1.5, 6)
def loss1(b, i):     # 1 s
    r = Run(b, i, at=(60.0, 0.0)); r.blind = lambda t: 0.6 <= t < 1.6; r.run(6.0); return r.rails, far(r.a(), 2.0, 6)
def flicker(b, i):   # seen 20 ms of each 120 ms
    r = Run(b, i, at=(60.0, 0.0)); r.blind = lambda t: (t % 0.12) > 0.02; r.run(8.0); return r.rails, far(r.a(), 3, 8)
def odd(b, i):       # every other frame 30 mm off
    r = Run(b, i, at=(60.0, 0.0)); r.see = lambda t, xy, n: [(t, xy + (0 if n % 2 or t < 1 else 30))]; r.run(8.0); return r.rails, far(r.a(), 3, 8)
def odd3(b, i):      # every third
    r = Run(b, i, at=(60.0, 0.0)); r.see = lambda t, xy, n: [(t, xy + (0 if n % 3 or t < 1 else 30))]; r.run(8.0); return r.rails, far(r.a(), 3, 8)
def double(b, i):    # every frame twice, 0.1 ms apart, each with a noise of its own
    r = Run(b, i, at=(60.0, 0.0)); g = np.random.default_rng(i); r.see = lambda t, xy, n: [(t - 1e-4, xy), (t, xy + g.normal(0, .2, 2))]; r.run(8.0); return r.rails, far(r.a(), 3, 8)
def twinodd(b, i):   # now and then a frame 40 mm off comes twice, 0.1 ms apart
    r = Run(b, i, at=(60.0, 0.0)); r.see = lambda t, xy, n: [(t - 1e-4, xy + 40), (t, xy + 40.5)] if n % 100 == 0 else [(t, xy)]; r.run(8.0); return r.rails, far(r.a(), 2, 8)
def late(b, i):      # one frame in five 60 ms late
    r = Run(b, i, at=(60.0, 0.0)); r.see = lambda t, xy, n: [(t, xy)]
    old = r.frames; r.run(8.0); return r.rails, far(r.a(), 3, 8)
def stall(b, i):     # the host stands for 0.3 s once a second
    r = Run(b, i, at=(60.0, 0.0)); r.stall = lambda t: t > 0.5 and (t % 1.0) < 0.3; r.run(8.0); return r.rails, far(r.a(), 3, 8)
def stall1(b, i):    # 1 s, once, while the ball is being pushed or on its way
    r = Run(b, i, at=(40.0, 0.0)); r.stall = lambda t: 0.3 < t < 1.3; r.run(8.0); return r.rails, max(0, -r.a()[:,1].min())
def kick(b, i):      # hit at rest: 300 mm/s
    r = Run(b, i).run(3.0); r.x[2:4] = (300.0, 0.0); r.x[16] = 0; r.run(4.0); return r.rails, far(r.a(), 3, 7)
def jumps(b, i):     # a new target every 0.35 s
    r = Run(b, i); g = np.random.default_rng(i)
    for _ in range(20): r.law.set_target(g.uniform(-60, 60, 2)); r.run(0.35)
    r.law.set_target([0, 0]); r.run(3.0); return r.rails, far(r.a(), 0, 10)
def lean4(b, i):     # the plate leans 4 deg
    r = Run(b, i, at=(60.0, 0.0), lean=(G * math.sin(math.radians(4)) / 1.55, 0.0)).run(8.0); return r.rails, far(r.a(), 4, 8)
def noisy(b, i):
    r = Run(b, i, at=(60.0, 0.0), noise=1.0).run(8.0); return r.rails, far(r.a(), 3, 8)
import loop as L
if __name__ != "__main__": sys.argv = ["x"]; 
t0 = time.time()
want = sys.argv[1:] or ["hand", "hand20", "start60", "start16", "flip", "loss", "loss1", "flicker", "odd", "odd3", "double", "twinodd", "stall", "stall1", "kick", "jumps", "lean4", "noisy"]
if __name__ == "__main__":
    for n in want: case(n, globals()[n])
    print("%.0f s" % (time.time() - t0))
