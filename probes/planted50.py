"""PROBE (review of law-next 3ce379fa9). One fault at a time in what is new, and the tests of the balance that see it. planted_law.py [NAME...]"""
import os, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
E, K, B = "control/estimator.py", "control/kfkernel.py", "control/balancer.py"
V = {
    "the limit as before": (B, "PAST_MM = 50.0", "PAST_MM = 25.0"),
    "the limit 75": (B, "PAST_MM = 50.0", "PAST_MM = 75.0"),
    "the limit 100": (B, "PAST_MM = 50.0", "PAST_MM = 100.0"),
    "the last sight not counted": (B, "late, lo, hi = age + self.lag", "late, lo, hi = self.lag"),
    "none": (E, "", ""),
    "never forgotten": (E, "if self.x is not None and self.t < self._hit <= t:", "if False:"),
    "forgotten, not taken on": (E, "            if self._m[kfkernel.LIES] == 0:\n                kfkernel.on(self.x, np.array", "            if False:\n                kfkernel.on(self.x, np.array"),
    "ten times as long": (E, "self.t + 2 * FRAME_S", "self.t + 20 * FRAME_S"),
    "a hit ball that lay lies": (E, "self.x is not None and self.t >= self._hit and bool", "self.x is not None and bool"),
    "no hit at all": (K, "    hit = m[COUNT] == kept and _hit(", "    hit = False and _hit("),
    "a hit as fast as it looks": (K, "    w = s.v0 * s.v0 / (s.v0 * s.v0 + 2 * R / (gap * gap))\n    now", "    w = 1.0\n    now"),
    "creep without the blur": (K, "math.sqrt(m[NOISE] + blur)\n    far = max(OFF_MM, 4 * sig)", "math.sqrt(m[NOISE])\n    far = max(OFF_MM, 4 * math.sqrt(m[NOISE] + blur))"),
    "no tilt before the oldest input": (K, "    a0, a1 = A[0, 2], A[0, 3]\n", "    a0 = a1 = 0.0\n"),
    "as old as it can be": (E, "return t - self._late / 2,", "return t - self._late,"),
    "taken at its word": (E, "return t - self._late / 2,", "return t,"),
    "no less said": (E, "self._late**2 / 12", "0.0"),
    "a run-up leads a held ball": (B, "led = on is self.way and not isinstance(on, RunUp)", "led = on is self.way"),
    "nothing leads a held ball": (B, "led = on is self.way and not isinstance(on, RunUp)", "led = False"),
}
T = "test_ballfilter test_ball_push test_balance_sensing test_balance_heard test_ballplay test_balance_ending test_held_ball test_ballthrow test_balancer test_pointplan test_ballgate test_kfkernel"
FILES = [f"tests/{t}.py" for t in T.split() if (ROOT / f"tests/{t}.py").is_file()]
print(len(FILES), "files", flush=True)
for name in sys.argv[1:] or V:
    t0, (file, old, new) = time.time(), V[name]
    p = ROOT / file; was = p.read_text()
    if old:
        assert was.count(old) == 1, (name, was.count(old))
        p.write_text(was.replace(old, new))
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-n", "4", "-m", "not timing", "-p", "no:cacheprovider", *FILES], cwd=ROOT, capture_output=True, text=True,
                       env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "NUMBA_CACHE_DIR": "/tmp/nb-" + str(abs(hash(name)))})
    p.write_text(was)
    lines = (r.stdout + r.stderr[-600:]).split("\n")
    print(f"== {name}: rc {r.returncode} ({time.time() - t0:.0f} s)\n" + "\n".join(x[:200] for x in lines if x.startswith(("FAILED", "ERROR")) or " passed" in x or " failed" in x), flush=True)
