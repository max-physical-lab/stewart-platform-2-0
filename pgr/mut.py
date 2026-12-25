"""The reviewer's mutants. mut.py FIRST LAST -> one line each."""
import os, shutil, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

P, B, Y, M, L, S, T = "control/pointplan.py", "control/balancer.py", "host/session/ballplay.py", "host/base/ballmarks.py", "control/balltests.py", "evals/scenarios.py", "host/safety/trialmeter.py"
MUTANTS = [
    ("a ball is held until it has come 5 mm", P, "HELD_MM, HELD_S = 1.0, 0.2", "HELD_MM, HELD_S = 5.0, 0.2"),
    ("any progress at all is progress", P, "if self._s >= self._far + HELD_MM:", "if self._s > self._far:"),
    ("only a crossing down lets go", P, "self._fast is not None and self._fast != (share >= 1)", "bool(self._fast) and share < 1"),
    ("the first sight counts as a crossing", P, "self._fast is not None and self._fast != (share >= 1)", "self._fast != (share >= 1)"),
    ("the speed in any direction counts", P, "share = float(self._u @ np.asarray(vel)) / self._speed", "share = math.hypot(*vel) / self._speed"),
    ("the point is as far as the ball is from it, not along the line", P, "self._n = float(self._u @ (past - start))", "self._n = math.dist(past, start) + 5.0"),
    ("the time allowed leaves out the way to the point", P, "2 * (float(traj.duration) + max(self._n, 0.0) / self._speed)", "2 * float(traj.duration) + 1.0"),
    ("the lean goes on growing at ten times the rate", P, "self._lean = HELD_JERK *", "self._lean = 10 * HELD_JERK *"),
    ("the way follows the ball off the line too", P, "return self._start + self._s * self._u, v[0]", "return self._at, v[0]"),
    ("the run-up jerks twice as hard", P, "THROW_JERK = 3500.0", "THROW_JERK = 7000.0"),
    ("the run-up may ask ten times the cap", P, "inp.max_acceleration, inp.max_jerk = [math.hypot(vel[0], vel[1])], [a_max], [THROW_JERK]", "inp.max_acceleration, inp.max_jerk = [math.hypot(vel[0], vel[1])], [10 * a_max], [THROW_JERK]"),
    ("the next way goes on from a run-up that is over", B, "self.way, self.walked = None, None if isinstance(self.way, RunUp) else self.way", "self.way, self.walked = None, self.way"),
    ("the run-up is within the plan's share of the cap", B, "throw(est[\"pos\"], self.r, self.thrown, self.a_cap)", "throw(est[\"pos\"], self.r, self.thrown, self.spec.plan * self.a_cap)"),
    ("a push of before counts for this one", M, "if when - 0.01 <= q[0] <= until - BACK_S]", "if q[0] <= until - BACK_S]"),
    ("a push is made only as it was ordered", M, "if when - 0.01 <= q[0] <= until - BACK_S]", "if when - 0.01 <= q[0] <= when + 0.7]"),
    ("half the speed is a push", M, "PUSH_MIN = 0.75", "PUSH_MIN = 0.5"),
    ("a push is told when it is seen, not when it was made", Y, "self.pushed(self.law.thrown_at, self.throwing)", "self.pushed(self.law.thrown_at + 0.3, self.throwing)"),
    ("the last push is kept to be told with the next", Y, "            self.pushed(self.law.thrown_at, self.throwing)\n            self.throwing = None\n", "            self.pushed(self.law.thrown_at, self.throwing)\n            self.throwing = (0.0, 1.0)\n            self.law.thrown_at = None\n"),
    ("the targets told are on the plant's clock", S, "log[\"told\"], log[\"pushed\"] = ([(t - t0, x, y) for t, x, y in rows]", "log[\"told\"], log[\"pushed\"] = ([(t, x, y) for t, x, y in rows]"),
    ("the run-up of H2 on is 70 mm", L, "run_up: float = 90.0", "run_up: float = 70.0"),
    ("a run-up the ball is lost on is taken up again", B, "self.way = self.walked = self.thrown = None", "self.walked = self.thrown = None"),
    ("a target told on a run-up leaves the throw due", B, "self.r, self.way_due, self.thrown = r, True, None", "self.r, self.way_due = r, True"),
]
TESTS = [f"tests/test_{x}.py" for x in ("pointplan", "balltests", "balljudge", "ball_ladder", "ballthrow", "ballplay", "balancer")]


def one(n):
    name, file, old, new = MUTANTS[n]
    tree = Path(f"/tmp/pgrmut{n}")
    shutil.rmtree(tree, ignore_errors=True)
    shutil.copytree(".", tree, ignore=shutil.ignore_patterns(".git", "node_modules", ".venv", "target", "run-out"), symlinks=True)
    text = (tree / file).read_text()
    assert text.count(old) == 1, (name, text.count(old))
    text = text.replace(old, new)
    if "self._at, v[0]" in new:
        was = "self._s = float(self._u @ (np.asarray(pos) - self._start))"
        assert text.count(was) == 1
        text = text.replace(was, was + "\n        self._at = np.asarray(pos, float)").replace("        self._s = 0.0  #", "        self._at = start\n        self._s = 0.0  #")
    (tree / file).write_text(text)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "-m", "not timing", *TESTS], cwd=tree, capture_output=True, text=True, check=False, env={**os.environ, "PYTHONPATH": str(tree)})
    shutil.rmtree(tree, ignore_errors=True)
    said = [x for x in r.stdout.splitlines() if x.startswith(("FAILED", "ERROR"))] or r.stdout.splitlines()[-1:] or [r.stderr[-300:]]
    return f"{'killed' if r.returncode == 1 else 'LIVES' if r.returncode == 0 else f'rc {r.returncode}'}  {n} {name}: {said[0][:200]}"


with ThreadPoolExecutor(4) as pool:
    for row in pool.map(one, range(int(sys.argv[1]), min(int(sys.argv[2]) + 1, len(MUTANTS)))):
        print(row, flush=True)
