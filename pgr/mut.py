"""The reviewer's mutants. mut.py FIRST LAST -> one line each."""
import os, shutil, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

P, B, Y, M, L, S, T = "control/pointplan.py", "control/balancer.py", "host/session/ballplay.py", "host/base/ballmarks.py", "control/balltests.py", "evals/scenarios.py", "host/safety/trialmeter.py"
MUTANTS = [
    ("nothing changed", P, "EASY = 1.3", "EASY = 1.3"),
    ("the next way forgets the ball's speed across the line", P, "return self._pos, self._vel, self.at(tau)[2]", "return self._pos, self._v * self._u, self.at(tau)[2]"),
    ("the next way starts on the line, not at the ball", P, "return self._pos, self._vel, self.at(tau)[2]", "return self.at(tau)[0], self._vel, self.at(tau)[2]"),
    ("the next way starts without the lean of the held ball", P, "return self._pos, self._vel, self.at(tau)[2]", "return self._pos, self._vel, self.at(tau)[2] - self._lean * self._u"),
    ("a ball is let go of at the point at any speed", P, "return past >= 0 and (self._v >= LET_GO * self._speed or past >= LET_GO_MM)", "return past >= 0"),
    ("EASY is of the whole speed, from the start of the run-up on", P, "EASY * v[0])", "EASY * self._speed)"),
    ("the time allowed is half as long again, not twice", P, "self.duration = 2 * (", "self.duration = 1.5 * ("),
    ("the run-up is within the plan's share of the cap", B, "throw(est[\"pos\"], self.r, self.thrown, self.a_cap)", "throw(est[\"pos\"], self.r, self.thrown, self.spec.plan * self.a_cap)"),
    ("a run-up is told on the plate's place of a tick before", B, "self.way.lead(est[\"pos\"], est[\"vel\"], t - self.way_t0)", "self.way.lead(est[\"pos\"] - 0.02 * est[\"vel\"], est[\"vel\"], t - self.way_t0)"),
    ("a ball far off its line is still on its way", B, "ON_WAY_MM = 25.0", "ON_WAY_MM = 250.0"),
    ("the speed is read only after the ball went through", M, "through - SPEED_S / 2", "through"),
    ("the speed is read for half a second more", M, "(t <= through + SPEED_S)]", "(t <= through + 0.5)]"),
    ("the ball may come through twice as late", M, "until, at + SPEED_S))", "until, at + 0.19))"),
    ("a push off a path is not judged for its speed", M, "for n, one in enumerate(pushes, 1) if (why := _unlike(n, one))", "for n, one in enumerate(pushes, 1) if (why := _unlike(n, one)) and one[\"mm_s\"] is None"),
    ("a push that failed is no reason for void", M, "return f\"push {n} was let go of with the ball not where it was to go through\"", "return None"),
    ("a push the law called off is told with the next", Y, "            self.throwing = (vx, vy)\n", "            self.throwing = self.throwing or (vx, vy)\n"),
    ("the targets told are not told", S, "lambda x, y: self.told.append((p.t, x, y))", "lambda x, y: None"),
    ("H1 starts 40 mm out", L, "Pushes(50.0, 60.0)", "Pushes(50.0, 40.0)"),
]
TESTS = [f"tests/test_{x}.py" for x in ("pointplan", "balltests", "balljudge", "ball_ladder", "ballthrow", "ballplay", "balancer", "balance_feasible", "ballrun")]


def one(n):
    name, file, old, new = MUTANTS[n]
    tree = Path(f"/tmp/pgrmut{n}")
    shutil.rmtree(tree, ignore_errors=True)
    shutil.copytree(".", tree, ignore=shutil.ignore_patterns(".git", "node_modules", ".venv", "target", "run-out"), symlinks=True)
    text = (tree / file).read_text()
    assert text.count(old) == 1, (name, text.count(old))
    text = text.replace(old, new)
    (tree / file).write_text(text)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "-m", "not timing", *TESTS], cwd=tree, capture_output=True, text=True, check=False, env={**os.environ, "PYTHONPATH": str(tree)})
    shutil.rmtree(tree, ignore_errors=True)
    said = [x for x in r.stdout.splitlines() if x.startswith(("FAILED", "ERROR"))] or r.stdout.splitlines()[-1:] or [r.stderr[-300:]]
    return f"{'killed' if r.returncode == 1 else 'LIVES' if r.returncode == 0 else f'rc {r.returncode}'}  {n} {name}: {said[0][:200]}"


with ThreadPoolExecutor(4) as pool:
    for row in pool.map(one, range(int(sys.argv[1]), min(int(sys.argv[2]) + 1, len(MUTANTS)))):
        print(row, flush=True)
