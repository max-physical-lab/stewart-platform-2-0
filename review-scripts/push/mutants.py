"""Mutants of the bias bound (control/estimator.py KFSpec.bias_max, BallKF._bounded): each is written into the checkout, the quick tests of the bound
run on it, and the file is put back by a plain copy. Exit 0: the tests are green as they stand and every mutant turns them red.

    uv run python review-scripts/push/mutants.py -o $OUT/mutants.json      (about 1 min a mutant)
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

E, B = "control/estimator.py", "control/balancer.py"
TESTS = ["tests/test_ball_push.py", "tests/test_balancer.py", "tests/test_kfkernel.py"]
IF, CUT = "        if b > self.spec.bias_max:\n", "            x[:, 2] *= self.spec.bias_max / b\n"
CALL = "x = self._bounded(x + np.outer(xy - x[:, 0], K))"
MUTANTS = {
    "no bound": (E, IF, "        if False:\n"),
    "bound 300": (E, "bias_max: float = 600.0", "bias_max: float = 300.0"),
    "bound 1200": (E, "bias_max: float = 600.0", "bias_max: float = 1200.0"),
    "cut to zero": (E, CUT, "            x[:, 2] = 0.0\n"),
    "turned about": (E, CUT, "            x[:, 2] *= -self.spec.bias_max / b\n"),
    "each axis by itself": (E, IF + CUT, "        x[:, 2] = np.clip(x[:, 2], -self.spec.bias_max, self.spec.bias_max)\n"),
    "one axis only": (E, CUT, "            x[0, 2] *= self.spec.bias_max / b\n"),
    "size of the speed": (E, "b = math.hypot(x[0, 2], x[1, 2])", "b = math.hypot(x[0, 1], x[1, 1])"),
    "before the frame, not after": (E, CALL, "x = self._bounded(x) + np.outer(xy - x[:, 0], K)"),
    "no trial may set it": (B, '    "bias_max",\n', ""),
}


def red() -> bool:
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", *TESTS], capture_output=True, text=True)
    if out.returncode not in (0, 1):  # (not a verdict of the tests: a broken mutant must not count as killed)
        raise SystemExit(out.stdout[-3000:] + out.stderr[-2000:])
    return out.returncode == 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-o", required=True)
    a = ap.parse_args()
    said = {"as it stands": "RED" if red() else "green"}
    print(said, flush=True)
    for name, (path, old, new) in MUTANTS.items():
        f = Path(path)
        text = f.read_text()
        if text.count(old) != 1:
            raise SystemExit(f"{name}: its text is in {path} {text.count(old)} times")
        try:
            f.write_text(text.replace(old, new))
            said[name] = "killed" if red() else "SURVIVED"
        finally:
            f.write_text(text)
        print(name, said[name], flush=True)
    Path(a.o).write_text(json.dumps(said, indent=1))
    raise SystemExit(0 if set(said.values()) == {"green", "killed"} else 1)
