"""Mutants of the learnt fit and the led path (branch path-precise): each is written into the checkout, the tests that hold the line run on it, and the file is
put back by a plain copy. Exit 0: the tests are green as they stand and every mutant turns them red.
python mutants.py [--part I/N] [ID ...] (--check: only that every text is there once)"""
import subprocess, sys
from pathlib import Path
FIT, EST, BAL, REF, MODES = "control/ballfit.py", "control/estimator.py", "control/balancer.py", "control/reference.py", "host/session/modes.py"
F, R, P, L = ["tests/test_ballfit.py"], ["tests/test_ball_roll.py"], ["tests/test_balance_reference.py"], ["tests/test_balancer.py"]
PLAY, SENSE = ["tests/test_ballplay.py"], ["tests/test_balance_sensing.py"]
M = [
    # the fit
    ("fit-memory", FIT, "math.exp(-dt / MEMORY_S)", "1.0", F),
    ("fit-short", FIT, "MEMORY_S = 8.0", "MEMORY_S = 0.8", F),
    ("fit-odd-none", FIT, "            if self._odd < ODD_S:\n                return\n", "            if False:\n                return\n", F),
    ("fit-odd-ever", FIT, "            self.forget()\n        self._odd", "            return\n        self._odd", F),
    ("fit-odd-loose", FIT, "ODD, ODD_S = 3.5, 0.5", "ODD, ODD_S = 350.0, 0.5", F),
    ("fit-level", FIT, "s - _dot(self._m, p) / n for s, p", "s for s, p", F),
    ("fit-roll-neg", FIT, "roll = min(max((mu - gain * ua) / U, 0.0), self.roll_max)", "roll = min((mu - gain * ua) / U, self.roll_max)", F),
    ("fit-roll-max", FIT, "roll = min(max((mu - gain * ua) / U, 0.0), self.roll_max)", "roll = max((mu - gain * ua) / U, 0.0)", F),
    ("fit-gain-max", FIT, "gain = min(max((ma - roll * ua) / A, -self.answer_max), self.answer_max)", "gain = (ma - roll * ua) / A", F),
    ("fit-ticks", FIT, "self._noise = MISSED_S * (", "self._noise = 0.01 * MISSED_S * (", F),
    ("fit-sd-level", FIT, "math.sqrt(self._noise / n + spread / n**2)", "math.sqrt(self._noise / n)", F),
    ("fit-forget", FIT, "        self.now = UNKNOWN\n", "", F),
    # the filter
    ("res-sign", EST, "(-roll * min(", "(roll * min(", R),
    ("res-nofade", EST, "min(1.0, 2 * s / ROLLS - 1)", "1.0", R),
    ("res-nocap", EST, "min(1.0, 2 * s / ROLLS - 1)", "(2 * s / ROLLS - 1)", R),
    ("res-slow", EST, "if s <= ROLLS / 2:", "if s <= 0:", R),
    ("lag-fixed", EST, "2 * (self._noise_var() * FRAME_S / self.spec.bias_walk**2) ** (1 / 6)", "0.09", R),
    ("lag-none", EST, "return min(FRAME_AGE + 2 *", "return min(0 *", R),
    ("learn-slow", EST, ">= ROLLS and", ">= 0.0 and", R),
    ("learn-rail", EST, "<= self.spec.free_mm", "<= 1e9", R),
    ("learn-full", EST, "FULL = 0.95", "FULL = 95.0", R),
    ("learn-unseen", EST, "self.free < SETTLES or self.t - self.seen > NOISE_GAP", "self.free < SETTLES", R),
    ("learn-turned", EST, "            b = b - _own(self.fit.now, *self.led) + _own(self.fit.now, v, a)\n", "            pass\n", R),
    ("turn-none", EST, "                    self.x[:, 2] += d\n", "", R),
    ("turn-off", EST, "if now is not None and self.led is not None:", "if self.led is not None and now is None:", R),
    ("turn-begin", EST, "now = (self.x[:, 1].copy(), a.copy()) if led else None", "now = (self.x[:, 1].copy(), a.copy())", R),
    ("turn-replay", EST, "np.array(aa) + turned,", "np.array(aa),", R),
    ("turn-kept", EST, "        X[:m, :, 2] += turned\n", "", R),
    ("turn-now", EST, "        X[m, :, 2] += turned[-1]\n", "", R),
    ("turn-once", EST, "new.extend(zip(ts, X[:m], PP[:m], aa, dd, strict=True))", "new.extend(zip(ts, X[:m], PP[:m], aa, [np.zeros(2)] * m, strict=True))", R),
    ("bound-known", EST, "return x[:, 2] - (self.fit.now.answer - 1) * a if self.led is not None else x[:, 2]", "return x[:, 2]", R),
    ("lean-bound", EST, "self.spec.bias_max - fit.roll", "self.spec.bias_max", R),
    ("new-ball", EST, "        self.led, self.free = None, 0.0\n        self.fit.forget()\n", "        self.led, self.free = None, 0.0\n", R),
    # the law
    ("ff-none", BAL, "at[2] - resistance(at[1], roll)", "at[2]", R),
    ("ff-now", BAL, "at[2] - resistance(at[1], roll)", "at[2] - resistance(rd, roll)", R),
    ("led-none", BAL, 'est.get("led") or (est["bias"], 0.0, 1.0)', '(est["bias"], 0.0, 1.0)', R),
    ("answer-ff", BAL, "(f2 - b - back) / answer", "(f2 - b - back)", R),
    ("answer-back", BAL, "x1, a = self.x1 * answer, self.a * answer", "x1, a = self.x1, self.a", R),
    ("back-none", BAL, "            back = _clip(back, max((rate * answer - math.dist(f0, f2) * self.omega / 2) / math.sqrt(K[0]), self.spec.u))\n", "            pass\n", R),
    ("back-path", BAL, "(rate * answer - math.dist(f0, f2) * self.omega / 2)", "(rate * answer)", R),
    ("back-ball", BAL, "(rate * answer - math.dist", "(rate - math.dist", R),
    ("back-root", BAL, "/ math.sqrt(K[0])", "/ 0.4", R),
    ("join-none", BAL, "> self.spec.join:", "> 1e9:", R),
    ("join-end", BAL, "            self.way_due = isinstance(self.way, Path) and self.way.joined is not None", "            self.way_due = False", R),
    ("ease-none", BAL, "self.way, self.way_t0, self.way_due = eased(path, self.w_cap)", "self.way, self.way_t0, self.way_due = path", P),
    ("ease-check", BAL, "check(eased(path, self.w_cap), self.a_cap, reach)", "check(path, self.a_cap, reach)", P),
    ("ctl-roll", BAL, '    "roll_max",\n', "", L),
    ("ctl-off", BAL, '"plan", "roll_max", "answer_max")', '"plan")', L),
    # the path
    ("ease-over", REF, "while _turns(p, c) > rate and c.over * EASE <= room:", "while c.over * EASE <= room:", P),
    ("ease-room", REF, "while _turns(p, c) > rate and c.over * EASE <= room:", "while _turns(p, c) > rate:", P),
    ("join-ramp", REF, "math.inf, JOIN_RAMPS * self.ramp,", "math.inf, 0.6 * self.ramp,", R),
    ("join-place", REF, "            p = p + complex(x, y)\n", "", P),
    # the host
    ("host-always", MODES, "isinstance(self.policy, Follows) and self.policy.path is not None", "True", PLAY),
    ("host-never", MODES, "isinstance(self.policy, Follows) and self.policy.path is not None", "False", PLAY),
    ("host-level", MODES, "self.est.predict(t, ball_accel(pose - self.level, self.k), led)", "self.est.predict(t, ball_accel(pose, self.k), led)", SENSE + ["tests/test_balance_start.py"]),
    ("host-told", MODES, '"led": st["led"] is not None', '"led": False', PLAY),
]
def red(tests): return subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *tests], capture_output=True, text=True)
args = sys.argv[1:]; part, of = 0, 1
if "--part" in args: i = args.index("--part"); part, of = map(int, args[i + 1].split("/")); del args[i : i + 2]
ids = [a for a in args if not a.startswith("--")]; bad = []
for i, f, a, b, _ in M:
    if Path(f).read_text().count(a) != 1: bad.append(f"{i}: text found {Path(f).read_text().count(a)} times")
if bad: sys.exit("\n".join(bad))
print(len(M), "texts found")
if "--check" in args: sys.exit(0)
mine = [m for n, m in enumerate(M) if n % of == part and (not ids or m[0] in ids)]
for t in {tuple(m[4]) for m in mine}:
    r = red(t)
    if r.returncode: sys.exit(f"{t} red as it stands\n{r.stdout[-2000:]}")
alive = []
for i, f, a, b, tests in mine:
    p = Path(f); was = p.read_text(); p.write_text(was.replace(a, b))
    try: r = red(tests)
    finally: p.write_text(was)
    line = [x for x in r.stdout.splitlines() if x.startswith("FAILED")][:1]
    print(i, "killed" if r.returncode == 1 else f"ALIVE rc {r.returncode}", *(line or [r.stdout[-200:]]), flush=True)
    if r.returncode != 1: alive.append(i)
print("alive:", alive); sys.exit(bool(alive))
