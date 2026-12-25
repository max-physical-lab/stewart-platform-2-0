"""PROBE. One change at a time to law-held-b, to isolate what throws a ball that comes to lie, and what leaves one stuck: python probes/cause.py VARIANT[,VARIANT…] OUTDIR
base; cap: the learnt pull is never more off the level than any relief (300 mm/s²), nor the level more than any lean (220); stand: a ball that lies says what friction can hold, not what drags it (400);
both; total: the push's limit holds for the whole tilt; far: how hard to push is counted from the target, not from the point of the way that waits for the ball."""
import json, os, shutil, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numbs
K, B = "control/kfkernel.py", "control/balancer.py"
WITHIN = '''@numba.njit(cache=True)
def _within(x):
    n = math.sqrt(x[6] * x[6] + x[7] * x[7])
    if n > 220.0:
        x[6], x[7] = x[6] * 220.0 / n, x[7] * 220.0 / n
    ex, ey = x[4] - x[6], x[5] - x[7]
    n = math.sqrt(ex * ex + ey * ey)
    if n > 300.0:
        x[4], x[5] = x[6] + ex * 300.0 / n, x[7] + ey * 300.0 / n


@numba.njit(cache=True)
def ahead(x, a0, a1, dt, s):'''
CAP = [(K, "@numba.njit(cache=True)\ndef ahead(x, a0, a1, dt, s):", WITHIN),
       (K, "    x[5] += (x[11] * vx + x[12] * vy) * dt\n", "    x[5] += (x[11] * vx + x[12] * vy) * dt\n    _within(x)\n"),
       (K, "        _lay(x, P, m, Z, t, z0, z1, blur, a0, a1, R, s)\n        return\n", "        _lay(x, P, m, Z, t, z0, z1, blur, a0, a1, R, s)\n        _within(x)\n        return\n"),
       (K, "    x[9] = min(max(x[9], -GAIN_MAX), GAIN_MAX)\n", "    x[9] = min(max(x[9], -GAIN_MAX), GAIN_MAX)\n    _within(x)\n"),
       (K, "        told_alone(x, P, 5, -(1 + x[9]) * a1, sd * sd)\n", "        told_alone(x, P, 5, -(1 + x[9]) * a1, sd * sd)\n        _within(x)\n")]
STAND = [(K, "sd = max(SAYS * x[8], SAYS_MIN)", "sd = max(SAYS * x[8], 400.0)")]
TOTAL = [(B, "u = _clip(u - self.push * e / d + b, self._most(d, age, est)) - b", "u = _clip(_clip(u - self.push * e / d + b, self._most(d, age, est)) - b, self._most(d, age, est))")]
FAR = [(B, "self._most(d, age, est)) - b", "self._most(max(d, math.dist(est[\"pos\"], self.r) if self.path is None else 0.0), age, est)) - b")]
numbs.V.update({"cap": CAP, "stand": STAND, "both": CAP + STAND, "total": TOTAL, "far": FAR, "all": CAP + STAND + FAR})

# (on the author's fix, cloud/law-held-b-q1:) where the pull is bounded, in mm/s² (350 is `uneven`), and how hard to push counted from the target
for n, sd in (("b300", 300 / 350), ("b500", 500 / 350), ("b1000", 1000 / 350), ("boff", 1e6)):
    numbs.V[n] = [(K, "PULL_SD = 2.0", f"PULL_SD = {sd:.4f}")]
numbs.V["far2"] = [(B, "most, push = self._most(d, age, est)", "most, push = self._most(max(d, math.dist(est[\"pos\"], self.r) if self.path is None else 0.0), age, est)")]

# (on cloud/law-held-b-q7:) late0: the push's room does not count the time until the camera sees the ball roll; path0: nor does a path's; path15: a path's room is 15 mm more
LATE = "        late += math.sqrt(2 * OFF_MM / a)\n"
numbs.V["late0"] = [(B, LATE, "")]
numbs.V["path0"] = [(B, LATE, "        late += 0.0 if self.path is not None else math.sqrt(2 * OFF_MM / a)\n")]
numbs.V["path15"] = [(B, "far = d if isinstance(self.way, Path)", "far = d + 15.0 if isinstance(self.way, Path)")]

if __name__ == "__main__":
    out, t0 = sys.argv[2], time.time()
    only = sys.argv[3].split(",") if len(sys.argv) > 3 else None  # the tags to run
    for name in sys.argv[1].split(","):
        d = numbs.tree(name)
        env = {**os.environ, "PYTHONPATH": str(d)}
        for tag, cmd in (("F", ["lab/fast.py", "main", "F1,F3,F5", "0-39", "tennis,rand", "-j", "4", "--short"]), ("GH", ["lab/fast.py", "main", "G1,G2,H1,H6", "100-107", "tennis,rand", "-j", "4", "--short"]),
                         ("hand", ["probes/poison.py", "hold,taken,handend,endheld,kick", "tennis,golf", "0.5,1.5", "300-303", "-j", "4"]), ("class", ["probes/ballclass.py", "G2", "0", "-j", "4"]), ("F3g", ["probes/ballclass.py", "F3", "0-3", "-j", "4"]), ("F6", ["lab/fast.py", "main", "F2,F4,F6,F7,F8", "100-119", "tennis,rand", "-j", "4", "--short"])):
            if only and tag not in only:
                continue
            r = subprocess.run([sys.executable, *cmd, "-o", f"{out}/{name}-{tag}.jsonl"], cwd=d, capture_output=True, text=True, env=env)
            print(f"== {name} {tag} ({time.time() - t0:.0f} s)\n" + (r.stdout.strip() or r.stderr[-1500:]), flush=True)
        for l in open(f"{out}/{name}-F.jsonl") if not only or "F" in only else ():
            v = json.loads(l)
            if (v.get("path") or {}).get("max_mm", 0) > 35:
                print("   off", v["test"], v["seed"], v["truth"], v["path"]["max_mm"], "rail", v["rail"]["contacts"])
        shutil.rmtree(d)
