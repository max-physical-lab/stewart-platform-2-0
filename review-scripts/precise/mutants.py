"""Mutants of the learnt resistance (branch path-precise): each is written into the checkout, the tests that hold the line run on it, and the file is put back
by a plain copy. Exit 0: the tests are green as they stand and every mutant turns them red. python mutants.py [ID ...] (--check: only that every text is there once)"""
import subprocess, sys
from pathlib import Path
EST, BAL, MODES = "control/estimator.py", "control/balancer.py", "host/session/modes.py"
ROLL, LAW, PLAY, MODE = ["tests/test_ball_roll.py"], ["tests/test_balancer.py"], ["tests/test_ballplay.py", "-k", "resistance"], ["tests/test_ballplay.py", "tests/test_balance_start.py"]
M = [
    ("res-sign", EST, "(-roll * min(", "(roll * min(", ROLL),
    ("res-nofade", EST, "min(1.0, 2 * s / ROLLS - 1)", "1.0", ROLL),
    ("res-nocap", EST, "min(1.0, 2 * s / ROLLS - 1)", "(2 * s / ROLLS - 1)", ROLL),
    ("res-slow", EST, "if s <= ROLLS / 2:", "if s <= 0:", ROLL),
    ("learn-slow", EST, "if s < ROLLS:", "if s < ROLLS / 4:", ROLL),
    ("learn-told", EST, "float(x[0, 2]) + self.told * ux, float(x[1, 2]) + self.told * uy", "float(x[0, 2]), float(x[1, 2])", ROLL),
    ("learn-keep", EST, "keep = math.exp(-dt / ROLL_S)", "keep = 1.0", ROLL),
    ("learn-keep10", EST, "ROLL_S = 8.0", "ROLL_S = 0.8", ROLL),
    ("learn-free", EST, "ROLL_FREE_S = 0.3", "ROLL_FREE_S = 1e-9", ROLL),
    ("learn-freer", EST, "ROLL_FREE_S = 0.3", "ROLL_FREE_S = 3.0", ROLL),
    ("learn-lean", EST, "(self._both - (bx * ax + by * ay) / n)", "self._both", ROLL),
    ("learn-turned", EST, "(ROLL_FREE_S + n - (ax * ax + ay * ay) / n)", "(ROLL_FREE_S + n)", ROLL),
    ("learn-neg", EST, "min(max(fit, 0.0), self.spec.roll_max)", "min(fit, self.spec.roll_max)", ROLL),
    ("learn-max", EST, "min(max(fit, 0.0), self.spec.roll_max)", "max(fit, 0.0)", ROLL),
    ("tell-none", EST, "a = a + resistance(self.x[:, 1], self.told)", "a = a + 0.0", ROLL),
    ("bound-told", EST, "told = resistance(x[:, 1], self.told)", "told = np.zeros(2)", ROLL),
    ("bound-kept", EST, "(self.spec.bias_max / b) - told", "(self.spec.bias_max / b)", ROLL),
    ("state-bias", EST, '"bias": self.x[:, 2] + resistance(self.x[:, 1], self.told)', '"bias": self.x[:, 2].copy()', ROLL),
    ("state-told", EST, '"told": self.told', '"told": 0.0', ROLL),
    ("told-always", EST, "self.roll if rolls else 0.0", "self.roll", ROLL),
    ("told-never", EST, "self.roll if rolls else 0.0", "0.0", ROLL),
    ("host-always", MODES, "isinstance(self.policy, Follows) and self.policy.path is not None", "True", PLAY),
    ("host-never", MODES, "isinstance(self.policy, Follows) and self.policy.path is not None", "False", PLAY),
    ("host-pose", MODES, "ball_accel(pose - self.level, self.k), rolls", "ball_accel(pose, self.k), rolls", MODE),
    ("new-ball", EST, "        self._z.clear()\n        self._forget_roll()\n", "        self._z.clear()\n", ROLL),
    ("ff-none", BAL, "at[2] - resistance(at[1], told)", "at[2]", ROLL),
    ("ff-now", BAL, "at[2] - resistance(at[1], told)", "at[2] - resistance(rd, told)", ROLL),
    ("b-kept", BAL, "            b = b - resistance(est[\"vel\"], told)\n", "", ROLL),
    ("ctl-roll", BAL, '    "roll_max",\n', "", LAW),
    ("ctl-off", BAL, '"plan", "roll_max")', '"plan")', LAW),
]
def red(tests): return subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *tests], capture_output=True, text=True)
ids = [a for a in sys.argv[1:] if not a.startswith("--")]; bad = []
for i, f, a, b, _ in M:
    if Path(f).read_text().count(a) != 1: bad.append(f"{i}: text found {Path(f).read_text().count(a)} times")
if bad: sys.exit("\n".join(bad))
print(len(M), "texts found")
if "--check" in sys.argv: sys.exit(0)
for t in (ROLL, LAW, PLAY, MODE):
    r = red(t)
    if r.returncode: sys.exit(f"{t} red as it stands\n{r.stdout[-2000:]}")
alive = []
for i, f, a, b, tests in M:
    if ids and i not in ids: continue
    p = Path(f); was = p.read_text(); p.write_text(was.replace(a, b))
    try: r = red(tests)
    finally: p.write_text(was)
    line = [x for x in r.stdout.splitlines() if x.startswith("FAILED")][:1]
    print(i, "killed" if r.returncode == 1 else f"ALIVE rc {r.returncode}", *(line or [r.stdout[-200:]]), flush=True)
    if r.returncode != 1: alive.append(i)
print("alive:", alive); sys.exit(bool(alive))
