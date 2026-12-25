import numpy as np
from tests.test_balance_sensing import _feed
from control.estimator import KFSpec
import inspect
for push in (150.0, 400.0):
    for T in (1.0, 2.0, 4.0, 6.0):
        b, v = [], []
        for seed in range(8):
            if "push" in inspect.signature(_feed).parameters: s = _feed(0.02, seed=seed, until=T, push=push).state()
            elif push == 400.0: s = _feed(0.02, seed=seed, until=T).state()
            else: continue
            b.append(s["bias"][0]); v.append(s["vel"][0] - 30 - push * T)
        if b: print(push, T, "said", np.round(np.mean(b)), "from", np.round(min(b)), "to", np.round(max(b)), "speed off", np.round(np.max(np.abs(v)), 1))
