"""Planted faults in the lines of the learnt resistance; each in its own copy of the checkout, four at a time. python pv1/mutants.py K N: the K-th of N parts."""
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

EST, BAL, MODES = "control/estimator.py", "control/balancer.py", "host/session/modes.py"
TESTS = ["tests/test_ball_roll.py", "tests/test_ballplay.py", "tests/test_balancer.py", "tests/test_ball_push.py", "tests/test_balance_sensing.py", "tests/test_balance_start.py", "tests/test_balance_reference.py"]
M = [
    ("as-it-is", EST, "ROLLS = 60.0", "ROLLS = 60.0"),
    # a new ball, a lost one
    ("lost-keeps-roll", MODES, "            self.est = BallKF(self.k, self.kf)  # forgotten\n",
     "            old, self.est = self.est, BallKF(self.k, self.kf)\n            self.est.roll, self.est._rolled, self.est._missed, self.est._against, self.est._both = old.roll, old._rolled, old._missed, old._against, old._both\n"),
    ("restart-keeps-sums", EST, "        self._z.clear()\n        self._forget_roll()\n", "        self._z.clear()\n        self.roll = self.told = 0.0\n"),
    ("restart-keeps-told", EST, "        self._z.clear()\n        self._forget_roll()\n", "        self._z.clear()\n        told = self.told\n        self._forget_roll()\n        self.told = told\n"),
    # the frame's own predict and the kept inputs
    ("frame-not-told", MODES, "            self._predict(f.t, host.setpoint)\n", "            self.est.predict(f.t, ball_accel(host.setpoint - self.level, self.k))\n"),
    ("history-without", EST, "                a = a + resistance(self.x[:, 1], self.told)\n            self.hist.append(\n                (self.t, None if self.x is None else self.x.copy(), None if self.x is None else self.P.copy(), a.copy())\n            )\n",
     "            self.hist.append(\n                (self.t, None if self.x is None else self.x.copy(), None if self.x is None else self.P.copy(), a.copy())\n            )\n            if self.x is not None:\n                a = a + resistance(self.x[:, 1], self.told)\n"),
    # bounds
    ("roll_max-4000", EST, "roll_max: float = 400.0", "roll_max: float = 4000.0"),
    ("roll_max-150", EST, "roll_max: float = 400.0", "roll_max: float = 150.0"),
    # units and time
    ("per-tick", EST, "self._rolled = keep * self._rolled + dt\n", "self._rolled = keep * self._rolled + 1 / 800\n"),
    ("keep-3s", EST, "ROLL_S = 8.0", "ROLL_S = 3.0"),
    ("keep-80s", EST, "ROLL_S = 8.0", "ROLL_S = 80.0"),
    ("rolls-90", EST, "ROLLS = 60.0", "ROLLS = 90.0"),
    ("rolls-30", EST, "ROLLS = 60.0", "ROLLS = 30.0"),
    ("free-1", EST, "ROLL_FREE_S = 0.3", "ROLL_FREE_S = 1.0"),
    # the law
    ("b-by-path-speed", BAL, "b = b - resistance(est[\"vel\"], told)", "b = b - resistance(rd, told)"),
    ("ff-last-only", BAL, "f0, f1, f2 = (at[2] - resistance(at[1], told) for at in ahead)", "(f0, f1, f2) = [at[2] - (resistance(at[1], told) if n == 2 else 0.0) for n, at in enumerate(ahead)]"),
    ("ff-first-two", BAL, "f0, f1, f2 = (at[2] - resistance(at[1], told) for at in ahead)", "(f0, f1, f2) = [at[2] - (resistance(at[1], told) if n < 2 else 0.0) for n, at in enumerate(ahead)]"),
    ("ff-off-r", BAL, "at[2] - resistance(at[1], told)", "at[2] - resistance(est[\"vel\"], told)"),
    ("ff-double", BAL, "at[2] - resistance(at[1], told)", "at[2] - 2 * resistance(at[1], told)"),
    ("target-told", MODES, "self.policy.path is not None", "getattr(self.policy, \"way\", None) is not None"),
    ("state-roll-as-told", EST, '"told": self.told', '"told": self.roll'),
    ("bias-by-roll", EST, 'self.x[:, 2] + resistance(self.x[:, 1], self.told)', 'self.x[:, 2] + resistance(self.x[:, 1], self.roll)'),
    ("learn-one-axis", EST, "dt * (mx * ux + my * uy)", "dt * 2 * mx * ux"),
    ("learn-before-told", EST, "self.told = self.roll if rolls else 0.0\n", "self.told = (0.5 * self.roll + 0.5 * self.told) if rolls else 0.0\n"),
]


def one(m):
    name, f, a, b = m
    d = Path(os.environ.get("TMPDIR", "/tmp")) / f"pv1-{name}"
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(".", d, symlinks=True, ignore=shutil.ignore_patterns(".git", ".venv", "node_modules", "run-out", "target"))
    for link in (".venv", "node_modules", ".git"):
        if Path(link).exists():
            (d / link).symlink_to(Path(link).resolve())
    p = d / f
    was = p.read_text()
    if was.count(a) != 1:
        return f"{name}: text found {was.count(a)} times"
    p.write_text(was.replace(a, b))
    t = time.time()
    r = subprocess.run([str(Path(".venv/bin/python").absolute()), "-m", "pytest", "-q", "-x", "-m", "not timing", "-p", "no:cacheprovider", *TESTS], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(d), "SP2_NO_JOBDESK": "cloud session: no jobdesk", "NUMBA_CACHE_DIR": str(d / ".numba")})
    where = subprocess.run([str(Path(".venv/bin/python").absolute()), "-c", "import control.estimator as e; print(e.__file__)"], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(d)}).stdout.strip()
    line = [x for x in r.stdout.splitlines() if x.startswith(("FAILED", "ERROR"))][:1] or r.stdout.splitlines()[-1:]
    shutil.rmtree(d, ignore_errors=True)
    ok = where.startswith(str(d))
    return f"{name}: {'killed' if r.returncode == 1 else 'ALIVE' if r.returncode == 0 else 'rc ' + str(r.returncode)} {time.time() - t:.0f} s {'' if ok else 'WRONG TREE ' + where} {' '.join(line)[:260]}"


if __name__ == "__main__":
    if sys.argv[1] == "check":
        for n, f, a, _ in M:
            c = Path(f).read_text().count(a)
            print(n, c, "" if c == 1 else "<<<<")
        sys.exit()
    k, n = int(sys.argv[1]), int(sys.argv[2])
    with ThreadPoolExecutor(4) as ex:
        for x in ex.map(one, M[k::n]):
            print(x, flush=True)
