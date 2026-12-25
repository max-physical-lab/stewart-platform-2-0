"""Planted faults of the balance law that leaves a held ball alone, and of its filter: python review-scripts/heldrev/mutants.py OUT.jsonl [K/N] [--emu] [--list].
Each is written into one of four copies of the checkout and the tests named are run until one is red; a fault no test sees is a survivor. The tests run on the
code as it is first."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

LAW, KF, KER, MODES = "control/balancer.py", "control/estimator.py", "control/kfkernel.py", "host/session/modes.py"
L = [f"tests/{x}.py" for x in ("test_balancer", "test_balance_reference", "test_ball_push", "test_balance_feasible", "test_balance_envelope", "test_pointplan")]
F = [f"tests/{x}.py" for x in ("test_ballfilter", "test_kfkernel", "test_balance_sensing", "test_ball_push")]
M = [f"tests/{x}.py" for x in ("test_ballplay", "test_balance_sensing", "test_balance_heard", "test_modectx")]
EMU = [f"tests/{x}.py" for x in ("test_balance_still_emu", "test_balance_ending_emu", "test_unknown_ball_emu")]
FAULTS = [
    ("the way does not wait for the ball", LAW, "return 1.0 - _between(float((r - pos) @ v)", "return 1.0 - 0 * _between(float((r - pos) @ v)", L),
    ("a way that waits still asks its speed", LAW, "return r, goes * rd,", "return r, rd,", L),
    ("a way that waits still asks its acceleration", LAW, "*(goes * goes * way.at(", "*(way.at(", L),
    ("a throw waits", LAW, "if not way.thrown and not isinstance(way, Path):", "if not isinstance(way, Path):", L),
    ("a path waits", LAW, "if not way.thrown and not isinstance(way, Path):", "if not way.thrown:", L),
    ("the way waits for a ball that is ahead of it", LAW, "_between(float((r - pos) @ v) / speed", "_between(abs(float((r - pos) @ v)) / speed", L),
    ("the next way starts at full speed, however far the ball is behind", LAW, "return at[0], goes * at[1], goes * goes * at[2]", "return at", L),
    ("a ball that lies is led from where the way was", LAW, "            if est[\"lies\"] and not nearer:\n                on, self.push = None, 0.0  # (what leads and pushes it does so toward another place)\n", "", L),
    ("a ball that lies starts afresh with each target told", LAW, "if est[\"lies\"] and not nearer:", "if est[\"lies\"]:", L),
    ("a way walked long ago leads a ball that lies", LAW, "on is not None and on is self.way and math.dist", "on is not None and math.dist", L),
    ("the push is kept for a new place", LAW, "on, self.push = None, 0.0", "on = None", L),
    ("what the camera takes to see the ball roll is left out", LAW, "late += math.sqrt(2 * OFF_MM / a)", "late += 0.0", L),
    ("the push knows only how far the way is ahead", LAW, "far = d if isinstance(self.way, Path) else math.dist(est[\"pos\"], self.r)", "far = d", L),
    ("on a path the push knows the path's end", LAW, "far = d if isinstance(self.way, Path) else math.dist(est[\"pos\"], self.r)", "far = math.dist(est[\"pos\"], self.r)", L),
    ("the push grows behind its bound", LAW, "            if math.hypot(net[0], net[1]) <= most:\n                self.push = push\n", "            self.push = push\n", L),
    ("a ball nothing holds is left to its friction", LAW, "        if not est[\"holds\"]:\n            return False\n", "", L),
    ("a ball that lies 19 mm off has arrived", LAW, "<= NEAR_MM", "<= 2 * NEAR_MM", L),
    ("a fast ball is left to its drag", LAW, "speed < STOP_V and ", "", L),
    ("a rolling ball is left where it is, not where it stops", LAW, "e = e + v * (self.lag", "e = e + 0 * v * (self.lag", L),
    ("the way back begins at once", LAW, "s, v = 0" if False else "w, v = self.w_cap, a * late", "w, v = self.w_cap, 0 * a * late", L),
    ("a push may send it 100 mm past", LAW, "< d + PAST_MM", "< d + 4 * PAST_MM", L),
    ("the push does not know how old the sight is", LAW, "late, lo, hi = age + self.lag", "late, lo, hi = 0 * age + self.lag", L),
    ("the push does not know its distance", LAW, "< d + PAST_MM", "< PAST_MM", L),
    ("the drag is not added to the push's most", LAW, "return est[\"drag\"] + lo", "return lo", L),
    ("a ball out of sight is pushed on", LAW, " or (held and age > BLIND_S)", "", L),
    ("out of sight is half a second", LAW, "BLIND_S = 0.1 ", "BLIND_S = 0.5 ", L),
    ("the push is kept over a stay", LAW, "            self.push = 0.0\n            return _clip(-est", "            return _clip(-est", L),
    ("the push is kept over a roll", LAW, "        if not held or (self.way is not None and self.way.thrown):\n            self.push = 0.0\n", "        if not held or (self.way is not None and self.way.thrown):\n            pass\n", L),
    ("a thrown ball is pushed too", LAW, "if not held or (self.way is not None and self.way.thrown):", "if not held:", L),
    ("the push grows as fast near its place", LAW, "self.push + PUSH * _between(d, *BEHIND_MM) * dt", "self.push + PUSH * dt", L),
    ("the push does not grow", LAW, "self.push + PUSH *", "self.push + 0 *", L),
    ("the push grows by the tick, not by time", LAW, "_between(d, *BEHIND_MM) * dt", "_between(d, *BEHIND_MM) * 0.005", L),
    ("the push's most is not net of the level", LAW, "* e / d + est[\"level\"]\n", "* e / d + 0 * est[\"level\"]\n", L),
    ("the push's most is net of the pull, not of the level", LAW, "* e / d + est[\"level\"]\n", "* e / d + b\n", L),
    ("the push has no most", LAW, "u = _clip(net, most) - est[\"level\"]", "u = net - est[\"level\"]", L),
    ("a ball left alone is left on a level plate", LAW, "return _clip(-est[\"pull\"], self.a_cap)", "return _clip(0 * est[\"pull\"], self.a_cap)", L),
    ("a ball left alone is left by the plate's level", LAW, "return _clip(-est[\"pull\"], self.a_cap)", "return _clip(-est[\"level\"], self.a_cap)", L),
    ("the tilt wanted has no cap", LAW, "        return _clip(u, self.a_cap)\n\n    def __call__", "        return u\n\n    def __call__", L),
    ("the first step after a stall is as long as the stall", LAW, "rate * min(h, self.h_prev)", "rate * h", L),
    ("the second stage's rate is not held", LAW, "x1 - self.a, r / self.omega", "x1 - self.a, 10 * r / self.omega", L),
    ("no ball: the plate goes level, not by the level", LAW, "return _clip(-est[\"level\"], self.a_cap)", "return _clip(0 * est[\"level\"], self.a_cap)", L + M),
    ("no ball: as fast as it can", LAW, "(self._rest(est), min(self.w_level, r))", "(self._rest(est), r)", L),
    ("a ball found again goes on the old way", LAW, "            self.way = self.walked = self.thrown = None  # (a path", "            pass  # (a path", L + M),
    ("the feedforward does not lead by the drives' lag", LAW, "way.at(tau + self.lag + n / self.omega)", "way.at(tau + n / self.omega)", L),
    ("a step passed counts from its own start", KF, "end - max(start, self._at)", "end - start", F),
    ("a frame older than the last is taken", KF, " or (self.x is not None and t_meas <= self._at)", "", F),
    ("a frame that is no number is taken", KF, "not np.isfinite(xy).all() or ", "", F + M),
    ("a lost ball takes the level with it", KF, "            self._level[:] = *self._x[6:8], self.P[6, 6]\n", "            pass\n", F + M),
    ("the next ball's level is as unsure as the first's", KF, "self._x[6:8], self.P[6, 6]", "self._x[6:8], self.spec.level0**2", F),
    ("the pull told is the level's", KF, '"pull": x[4:6].copy()', '"pull": x[6:8].copy()', F),
    ("every ball is held by its friction", KF, '"holds": bool(kfkernel.holds(x, self.P))', '"holds": True', F),
    ("a ball that lies is taken on by the tilt", KF, "if self.x is not None and not self.lies:", "if self.x is not None:", F),
    ("a frame may be no later than a tick", KF, "< t - HISTORY:", "< t - 0.005:", F),
    ("the inputs before the frame count again", KF, "        while self._in and self._in[0][1] <= t_meas:\n            self._in.popleft()\n", "", F),
    ("two odd frames in a row are believed", KER, "    return far or n < 2\n", "    return far or n < 1\n", F),
    ("a frame far off is believed as the third one, on a line or not", KER, "    return far or n < 2\n", "    return n < 2\n", F),
    ("three far off are the ball wherever they are", KER, "if dx * dx + dy * dy <= ODD_SD * ODD_SD * R * (1 + w * w + (1 - w) * (1 - w)):", "if True:", F),
    ("no frame is odd", KER, "    if _odd(x, P, m, Z, t, z0, z1, R, s):\n        return\n", "", F),
    ("a rolling ball's frames are odd only where it cannot be", KER, "ODD_SD * ODD_SD * (1.0 if m[LIES] > 0 else m[MISS])", "ODD_SD * ODD_SD", F),
    ("what the frames miss by has no least", KER, "MISS_MIN = 0.01", "MISS_MIN = 1e-6", F),
    ("what the frames miss by is not learnt", KER, "        m[MISS] = max(", "        _ = max(", F),
    ("a ball that lies is judged by the rolling ball's misses", KER, "(1.0 if m[LIES] > 0 else m[MISS])", "m[MISS]", F),
    ("a ball that was hit is not followed", KER, "    if far and n == 2:", "    if far and n == 9:", F),
    ("a hit ball is as fast as its frames say, however close together", KER, "            w = s.v0 * s.v0 / (s.v0 * s.v0 + shows)\n", "            w = 1.0\n", F),
    ("the frames that show a hit are not kept", KER, "            _keep(m, Z, a[0], a[1], a[2])\n            _keep(m, Z, b[0], b[1], b[2])\n", "", F),
    ("a ball that lay comes loose three times as far off", KER, "far = max(OFF_MM, 4 * ", "far = 3 * max(OFF_MM, 4 * ", F),
    ("one frame off its place lets it roll", KER, " and lx * lx + ly * ly > far * far / 9:", ":", F),
    ("a creeping ball lies", KER, "if v > CREEP_V + 3 * on[4] * sig:", "if v > 1e3 * CREEP_V:", F),
    ("the creep tells nothing of the pull", KER, "            sd = max(CREEP_SAYS * x[8], SAYS_MIN)\n", "            sd = 1e6\n", F),
    ("a ball that lies does not say its pull", KER, "        sd = max(SAYS * x[8], SAYS_MIN)\n", "        sd = 1e6\n", F),
    ("it says it the wrong way round", KER, "zx, zy, most = -(1 + x[9]) * a0", "zx, zy, most = (1 + x[9]) * a0", F),
    ("what holds a ball beyond any place's pull is a place's", KER, "> most * most:  # (held", "> 1e9 * most:  # (held", F),
    ("the level is taken for any lean", KER, "    if lean > s.level0:", "    if lean > 1e9:", F),
    ("a camera that has got worse is not followed", KER, "            m[NOISE] *= 2", "            m[NOISE] *= 1", F),
    ("what is found far off tells the noise too", KER, "        if off < BESIDE * BESIDE:", "        if off < 1e9:", F),
    ("a place pulls without bound", KER, "    if far > most:\n        x[4], x[5] = x[6] + ex", "    if far > 1e9:\n        x[4], x[5] = x[6] + ex", F),
    ("a ball lies at 25 mm/s", KER, "STILL_S, STILL_V = 0.1, 8.0", "STILL_S, STILL_V = 0.1, 25.0", F),
    ("one that may roll freely lies as soon as another", KER, "UNSURE_V = 3.0", "UNSURE_V = 12.0", F),
    ("a ball without friction can lie", KER, "yes = x[8] >= FAINT and v < UNSURE_V", "yes = v < UNSURE_V", F),
    ("any drag is known to hold", KER, "return x[8] - math.sqrt(P[8, 8]) >= FAINT", "return x[8] >= FAINT", F),
    ("a fast ball may lie", KER, "    if x[2] * x[2] + x[3] * x[3] >= STOPS_V * STOPS_V:\n        return\n", "", F),
    ("a frame's blur does not reach the gain", KER, "s.adapt_scale * s.adapt_scale * m[NOISE]) + blur", "s.adapt_scale * s.adapt_scale * m[NOISE])", F),
    ("the pull of a place is never forgotten made up for", KER, "        P[of[i], of[i]] += any_[i]\n", "        P[of[i], of[i]] += 0.5 * any_[i]\n", F),
    ("the ball is never pushed by what is not known", KER, "P[2 + i, 2 + i] += s.accel * s.accel * dt", "P[2 + i, 2 + i] += 0.0 * dt", F),
    ("the level never changes", KER, "LEVEL_WALK, DRAG_WALK = 20.0, 10.0", "LEVEL_WALK, DRAG_WALK = 0.0, 0.0", F),
    ("a ball has no drag", KER, "    slows = 1 + x[8] * dt / math.sqrt(speed2 + SLOW * SLOW)\n", "    slows = 1.0\n", F),
    ("every ball feels the tilt alike", KER, "x[2] = (vx + ((1 + x[9]) * a0 + x[4]) * dt) / slows", "x[2] = (vx + (a0 + x[4]) * dt) / slows", F),
    ("the drag is not learnt", KER, "F[2, 8], F[3, 8] = -wx * dt / (n * slows), -wy * dt / (n * slows)", "F[2, 8], F[3, 8] = 0.0, 0.0", F),
    ("the drag's turning is left out", KER, "    turn = f * dt / (n * n * n * slows)\n", "    turn = 0.0\n", F),
    ("the pull's slope is not known to come of the way", KER, "F[10, 2], F[10, 4], F[10, 6] = -d * ex, -d * vx, d * vx", "F[10, 2], F[10, 4], F[10, 6] = 0.0, 0.0, 0.0", F),
    ("the noise is a mean, not a median", KER, "< HALF * m[NOISE]", "< m[NOISE]", F),
    ("the noise has no least", KER, " s.meas_mm * s.meas_mm / (s.adapt_scale * s.adapt_scale)\n    )", " 1e-6\n    )", F),
    ("frames over a gap tell the noise", KER, "    if t - a[0] >= NOISE_GAP:\n        return\n", "", F),
    ("a number told alone is as unsure as before", KER, "    P[i, i] = keep * was\n", "    P[i, i] = was\n", F),
    ("a ball let loose is where it was", KER, "    x[0], x[1], x[2], x[3] = on[0], on[1], on[2], on[3]\n", "    x[2], x[3] = on[2], on[3]\n", F),
    ("frames of a tenth of the time tell a speed", KER, "if c < 3 or t1 - first < (t1 - t0) / 2:", "if c < 3:", F),
    ("the estimate is the last frame's, not now's", KER, "        on(now, A, t, s)\n", "        pass\n", F),
    ("a ball that lies is taken on to the frame", KER, "if dt > 0 and m[LIES] == 0:", "if dt > 0:", F),
    ("the drag and the gain have no bound", KER, "    x[8] = min(max(x[8], 0.0), DRAG_MAX)\n    x[9] = min(max(x[9], -GAIN_MAX), GAIN_MAX)\n", "", F),
    ("the first pull does not know that it is the level's", KER, "        P[4 + i, 6 + i] = P[6 + i, 4 + i] = level[2]\n", "", F),
    ("an ending balance lets go at once", MODES, "t - self.still >= REST_S", "t - self.still >= 0", M + EMU),
    ("it lets go of a ball on a plate that still turns", MODES, "if self.put_down else not est[\"holds\"]", "if False else True", M + EMU),
    ("a ball put down that rolls away is not caught", MODES, "return self.ending and near and (self.put_down or est[\"lies\"])", "return self.ending and (self.put_down or (near and est[\"lies\"]))", M + EMU),
    ("a ball is put down while it rolls", MODES, "(self.put_down or est[\"lies\"])", "True", M + EMU),
    ("it is let go at 100 mm/s", MODES, "END_V = 10.0", "END_V = 100.0", M + EMU),
    ("a ball is never put down", MODES, "if self.levelling or self.put_down else state", "if self.levelling else state", M + EMU),
    ("a ball not seen for half a second is still followed", MODES, "            self.est.restart()\n        state", "            pass\n        state", M),
]


def tests(at: Path, files: list[str]) -> tuple[str | None, float]:
    """(the first test that is red, s)"""
    t0 = time.time()
    for f in files:
        r = subprocess.run(["sh", "tools/test-one.sh", f, "-x"], cwd=at, capture_output=True, text=True, env={**os.environ, "SP2_NO_JOBDESK": "cloud session: no jobdesk"})
        if r.returncode:
            red = [x for x in r.stdout.splitlines() if x.startswith(("FAILED", "ERROR"))]
            return (red[0][:230] if red else f"{f} rc {r.returncode}: " + (r.stdout + r.stderr)[-300:]), time.time() - t0
    return None, time.time() - t0


def main() -> int:
    here = Path(__file__).resolve().parents[2]
    faults = FAULTS
    if len(sys.argv) > 2 and "/" in sys.argv[2]:
        k, n = map(int, sys.argv[2].split("/"))
        faults = FAULTS[k - 1 :: n]
    bad = [(name, (here / f).read_text().count(old)) for name, f, old, _, _ in FAULTS if (here / f).read_text().count(old) < 1]
    print("not in the code:", bad)
    if "--list" in sys.argv:
        return bool(bad)
    workers = 1 if "--emu" in sys.argv else 4
    faults = [f for f in faults if (EMU[0] in f[4]) == (workers == 1)]
    out, free, tmp = open(sys.argv[1], "a"), Queue(), Path(tempfile.mkdtemp())
    for i in range(workers):
        shutil.copytree(here, tmp / str(i), symlinks=True, ignore=shutil.ignore_patterns(".git", "node_modules", "run-out"))
        free.put(tmp / str(i))

    def one(fault):
        name, file, old, new, files = fault
        at = free.get()
        src = (here / file).read_text()
        try:
            (at / file).write_text(src.replace(old, new, 1) if file else src)
            red, secs = tests(at, files)
        finally:
            shutil.copyfile(here / file, at / file)
            free.put(at)
        out.write(json.dumps({"fault": name, "file": file, "red": red, "s": round(secs)}) + "\n")
        out.flush()
        print("caught  " if red else "SURVIVES", f"{secs:4.0f} s", name, "|", (red or "")[:150], flush=True)
        return red

    with ThreadPoolExecutor(workers) as pool:
        clean = list(pool.map(one, [("the code as it is", LAW, "import math", "import math", fs) for fs in ((EMU,) if workers == 1 else (L, F, M))]))
        red = list(pool.map(one, faults))
    print("clean:", ["ok" if c is None else c for c in clean])
    print(f"{sum(r is not None for r in red)} of {len(red)} caught")
    return any(clean)


if __name__ == "__main__":
    sys.exit(main())
