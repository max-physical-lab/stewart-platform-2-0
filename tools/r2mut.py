"""Throwaway mutant runner for a review; never merged. usage: r2mut.py ID..."""

import pathlib
import subprocess
import sys

P, R = "host/cal/prepfit.py", "host/served/recalibrate.py"
M = {
    "base": [],
    "trimsign": [(P, "for i in range(6))]) + trim", "for i in range(6))]) - trim")],
    "bar2": [(P, "TURN_BAR_DEG = 1.0", "TURN_BAR_DEG = 2.0")],
    "transA": [(P, "((w - bias) / kg) @ A.T", "((w - bias) / kg) @ A")],
    "nobias": [(P, "((w - bias) / kg) @ A.T", "(w / kg) @ A.T")],
    "split3": [(P, "SPLIT = 5", "SPLIT = 3")],
    "noslip": [(R, 'raise _End("slipped", next', "(None and next")],
    "nowhy": [(R, 'raise _End("level", "; ".join(out["why"]))', "pass")],
    "headwin": [(P, "lo = max(ta + STILL_SKIP_S, tb - 1.0)", "lo = ta")],
}
for k in sys.argv[1:]:
    old = {}
    for f, a, b in M[k]:
        p = pathlib.Path(f)
        old.setdefault(p, p.read_text())
        s = p.read_text()
        assert s.count(a) == 1, (k, a)
        p.write_text(s.replace(a, b))
    for t in (["tests/test_prepfit.py"], ["tests/test_recalibrate.py", "-k", "level"]):
        r = subprocess.run(["sh", "tools/test-one.sh", *t], capture_output=True, text=True)
        print(k, t[0], "rc", r.returncode, r.stdout.strip().splitlines()[-1:], flush=True)
        for x in r.stdout.splitlines():
            if x.startswith("FAILED"):
                print("   ", x[:200], flush=True)
    for p, s in old.items():
        p.write_text(s)
