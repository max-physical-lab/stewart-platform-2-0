import cases as c
from loop import *
def noisy_at(s):
    def f(b, i): r = Run(b, i, at=(60.0, 0.0), noise=s).run(8.0); return r.rails, c.far(r.a(), 3, 8)
    return f
