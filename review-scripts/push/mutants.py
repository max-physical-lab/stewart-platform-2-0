"""Mutants of e65328d3e (the ball filter's bound on its bias). From the root of a bootstrapped checkout of that commit (or one on top of it):
   uv run python <this file> [--tests a.py,b.py] [ID ...]      (--check: only that every text is there once)
Four at a time, each in its own throwaway git worktree of $REV (HEAD) with this checkout's built products. Prints the first test that killed each.
Exit 0: every mutant was killed; 1: some survived; 2: nothing judged (the unchanged code fails)."""

import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

EST, BAL, CTX, MODES = "control/estimator.py", "control/balancer.py", "host/session/modectx.py", "host/session/modes.py"
TESTS = ["tests/test_ball_push.py", "tests/test_balancer.py", "tests/test_kfkernel.py", "tests/test_balance_sensing.py", "tests/test_modectx.py"]
IF = "        if b > self.spec.bias_max:\n"
CUT = "            x[:, 2] *= self.spec.bias_max / b\n"
NORM = "        b = math.hypot(x[0, 2], x[1, 2])\n"
CALL = "            x = self._bounded(x + np.outer(xy - x[:, 0], K))\n"
FREE = "            x = x + np.outer(xy - x[:, 0], K)\n"
MAX = "    bias_max: float = 600.0"
END = "        self.x, self.P, self.hist = X[m], PP[m], deque(new)\n"
RESTART = "        self.x = None\n        self.hist = deque((t, None"
M = [  # (id, [(file, text, what it becomes)])
    ("bound-removed", [(EST, CALL, FREE)]),
    ("bound-halved", [(EST, MAX, "    bias_max: float = 300.0")]),
    ("bound-doubled", [(EST, MAX, "    bias_max: float = 1200.0")]),
    ("bound-500", [(EST, MAX, "    bias_max: float = 500.0")]),
    ("bound-800", [(EST, MAX, "    bias_max: float = 800.0")]),
    ("cut-to-half", [(EST, CUT, "            x[:, 2] *= self.spec.bias_max / b / 2\n")]),
    ("cut-to-zero", [(EST, CUT, "            x[:, 2] = 0.0\n")]),
    ("sign", [(EST, CUT, "            x[:, 2] *= -self.spec.bias_max / b\n")]),
    ("compare-flipped", [(EST, IF, IF.replace(">", "<"))]),
    ("ratio-flipped", [(EST, CUT, "            x[:, 2] *= b / self.spec.bias_max\n")]),
    ("cut-x-only", [(EST, CUT, CUT.replace("x[:, 2]", "x[0, 2]"))]),
    ("cut-y-only", [(EST, CUT, CUT.replace("x[:, 2]", "x[1, 2]"))]),
    ("norm-x-only", [(EST, NORM, "        b = abs(x[0, 2])\n")]),
    ("norm-y-only", [(EST, NORM, "        b = abs(x[1, 2])\n")]),
    ("norm-max", [(EST, NORM, "        b = max(abs(x[0, 2]), abs(x[1, 2]))\n")]),
    ("norm-sum", [(EST, NORM, "        b = abs(x[0, 2]) + abs(x[1, 2])\n")]),
    ("norm-signed", [(EST, NORM, "        b = x[0, 2] + x[1, 2]\n")]),
    ("each-axis", [(EST, NORM + IF + CUT, "        x[:, 2] = np.clip(x[:, 2], -self.spec.bias_max, self.spec.bias_max)\n")]),
    ("cuts-speed-too", [(EST, CUT, CUT.replace("x[:, 2]", "x[:, 1:]"))]),
    ("cuts-speed-instead", [(EST, CUT, CUT.replace("x[:, 2]", "x[:, 1]"))]),
    ("cuts-all", [(EST, CUT, CUT.replace("x[:, 2]", "x[:]"))]),
    ("before-update", [(EST, CALL, "            x = self._bounded(x.copy())\n" + FREE)]),
    ("innovation-only", [(EST, CALL, "            x = x + self._bounded(np.outer(xy - x[:, 0], K))\n")]),
    ("now-only", [(EST, CALL, FREE), (EST, END, END + "        self.x = self._bounded(self.x.copy())\n")]),
    ("shown-only", [(EST, CALL, FREE), (EST, '"bias": self.x[:, 2].copy()', '"bias": self._bounded(self.x.copy())[:, 2]')]),
    ("on-tick-only", [(EST, CALL, FREE + "            if t_meas == t0:\n                x = self._bounded(x)\n")]),
    ("between-ticks-only", [(EST, CALL, FREE + "            if t_meas > t0:\n                x = self._bounded(x)\n")]),
    ("newest-only", [(EST, CALL, FREE + "            if i == len(hist) - 1:\n                x = self._bounded(x)\n")]),
    ("late-only", [(EST, CALL, FREE + "            if i < len(hist) - 1:\n                x = self._bounded(x)\n")]),
    ("spec-ignored", [(EST, IF, IF.replace("self.spec", "KFSpec()")), (EST, CUT, CUT.replace("self.spec", "KFSpec()"))]),
    ("spec-ignored-compare", [(EST, IF, IF.replace("self.spec", "KFSpec()"))]),
    ("spec-ignored-cut", [(EST, CUT, CUT.replace("self.spec", "KFSpec()"))]),
    ("no-trial-setting", [(BAL, '    "bias_max",\n', "")]),
    ("lost-after-restart", [(EST, RESTART, "        from dataclasses import replace\n\n        self.spec = replace(self.spec, bias_max=math.inf)\n" + RESTART)]),
    ("restart-keeps-bias", [
        (EST, RESTART, "        self._old = None if self.x is None else self.x[:, 2].copy()\n" + RESTART),
        (EST, "            x = np.column_stack([xy, np.zeros(2), np.zeros(2)])\n",
         "            x = np.column_stack([xy, np.zeros(2), getattr(self, '_old', np.zeros(2))])\n"),
    ]),
    ("trial-not-passed", [(CTX, "meas_mm=noise.meas_mm), **filt)", "meas_mm=noise.meas_mm))")]),
    ("lost-ball-forgets-it", [(MODES, "self.est = BallKF(self.k, self.kf)  # forgotten", "self.est = BallKF(self.k)  # forgotten")]),
    ("mode-ignores-it", [(MODES, "self.est = BallKF(k, kf)", "self.est = BallKF(k)")]),
]
FAILED = re.compile(r"^(?:FAILED|ERROR) (\S+.*?)(?: - .*)?$", re.M)
ROOT = Path.cwd()


def killer(tree: str, tests: list[str]) -> str:
    """The first test that fails in `tree` ('': all pass)."""
    env = {**os.environ, "SP2_NO_JOBDESK": "cloud session: no jobdesk", "OMP_NUM_THREADS": "1", "PYTHONPATH": tree}
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-rf", "-p", "no:cacheprovider", "-m", "not timing", *tests],
                       cwd=tree, env=env, capture_output=True, text=True)  # fmt: skip
    if p.returncode == 0:
        return ""
    found = FAILED.search(p.stdout)
    return found[1] if found else f"rc={p.returncode} " + (p.stdout + p.stderr)[-600:]


def main() -> int:
    args, tests = sys.argv[1:], TESTS
    if "--tests" in args:
        i = args.index("--tests")
        tests, args = args[i + 1].split(","), args[:i] + args[i + 2 :]
    ids = [a for a in args if a != "--check"]
    todo = [m for m in M if not ids or m[0] in ids]
    assert not set(ids) - {m[0] for m in M}, "an id that is no mutant"
    for i, edits in todo:
        for f, a, _ in edits:
            assert (ROOT / f).read_text().count(a) == 1, (i, a)
    if "--check" in sys.argv:
        print(len(todo), "mutants, each text there once")
        return 0
    trees: Queue = Queue()
    with tempfile.TemporaryDirectory() as tmp:
        try:
            for n in range(4):
                tree = f"{tmp}/{n}"
                subprocess.run(["git", "worktree", "add", "-q", "--detach", tree, os.environ.get("REV", "HEAD")], check=True)
                for d in ("web/assets", "cad/out"):
                    if (ROOT / d).exists():
                        os.symlink(ROOT / d, f"{tree}/{d}")
                trees.put(tree)

            def run(m):
                tree = trees.get()
                try:
                    for f, a, b in m[1]:
                        p = Path(tree, f)
                        p.write_text(p.read_text().replace(a, b))
                    k = killer(tree, tests)
                    print(f"{m[0]:22} {'killed by ' + k if k else 'SURVIVED'}", flush=True)
                    return m[0], k
                finally:
                    subprocess.run(["git", "-C", tree, "checkout", "-q", "."], check=True)
                    trees.put(tree)

            if run(("unchanged", []))[1]:
                print("the unchanged code fails: nothing judged")
                return 2
            with ThreadPoolExecutor(4) as pool:
                alive = [i for i, k in pool.map(run, todo) if not k]
        finally:
            for n in range(4):
                subprocess.run(["git", "worktree", "remove", "--force", f"{tmp}/{n}"], capture_output=True)
    print(f"{len(todo)} mutants, {len(alive)} survived: {' '.join(alive)}")
    return 1 if alive else 0


sys.exit(main())
