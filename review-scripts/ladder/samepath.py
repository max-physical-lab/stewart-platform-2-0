import importlib.util, sys, numpy as np, dataclasses
sys.path.insert(0, ".")
spec = importlib.util.spec_from_file_location("oldref", sys.argv[1]); old = importlib.util.module_from_spec(spec); sys.modules["oldref"] = old; spec.loader.exec_module(old)
from control.balltests import program
n = d = 0
for lvl in range(1, 7):
    for seed in range(20):
        p = program(f"F{lvl}", seed).path
        o = old.Path(p.terms, p.lap, p.ramp, p.duration)
        for t in (np.arange(-0.5, p.duration + 0.5, 0.0025), ):
            for a, b in zip(p.at(t), o.at(t)):
                n += a.size; d += int((a.view(np.int64) != b.view(np.int64)).sum())
        for t in np.random.default_rng(seed).uniform(-1, 25, 200):
            for a, b in zip(p.at(t), o.at(t)):
                n += a.size; d += int((np.asarray(a).view(np.int64) != np.asarray(b).view(np.int64)).sum())
print(n, "numbers,", d, "differ")
