"""The hub as it is served, but with F17 a circle the cone cannot give, F16 one past the reach and F15 with a push that is no number: what does it answer?"""
import runpy, sys, math
sys.path.insert(0, ".")
from control import balltests as b
F = list(b.LEVELS["F"])
F[16] = b.Follow("circle", 100.0, 1.2); F[15] = b.Follow("circle", 103.0, 6.0); F[14] = b.Follow("circle", 60.0, 2.5, do="push", over=1.2, speed=math.nan)
b.LEVELS["F"] = tuple(F)
sys.argv = ["host.server", *sys.argv[1:]]
runpy.run_module("host.server", run_name="__main__")
