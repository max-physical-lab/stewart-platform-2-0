import time, numpy as np
from numba.core.dispatcher import Dispatcher
from host.served.tickwarm import warm
from control.estimator import BallKF, HISTORY
warm()
late = []; c = Dispatcher.compile
def noted(self, sig):
    a = time.perf_counter(); r = c(self, sig); late.append((self.py_func.__qualname__, round(1e3 * (time.perf_counter() - a), 1))); return r
Dispatcher.compile = noted
k, z = BallKF(0.55), np.zeros(2)
k.predict(0.0, z); k.correct(0.0, z.copy()); k.state(); print("a ball's first state():", late)
late.clear()
for i in range(1, 80): k.predict(i / 200, z)
print("0.4 s without a frame:", late)
