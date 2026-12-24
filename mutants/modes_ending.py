"""Mutants of 93122b713 (a Balance ends with the ball at rest). In a clean, bootstrapped throwaway checkout of that commit, inside a jobdesk task or a
cloud session, from its root:   uv run python <this file> [ID …]      (--check: only that every text is there once)
Exit 0: every mutant was killed; 1: some survived; 2: nothing judged (the unchanged code fails)."""

import subprocess
import sys
from pathlib import Path

BAL, MODES, HOLD, METER = "control/balancer.py", "host/session/modes.py", "host/served/realhold.py", "host/safety/trialmeter.py"
QUICK = ["tests/test_ballplay.py", "tests/test_trialmeter.py", "tests/test_balance_control.py"]
EMU = ["tests/test_balltest_emu.py"]
M = [  # (id, file, text, what it becomes, tests)
    ("rest-sign", BAL, "return _clip(-np.asarray(est.get(", "return _clip(np.asarray(est.get(", QUICK),
    ("rest-noclip", BAL, '(0.0, 0.0)), float), self.a_cap)', '(0.0, 0.0)), float), 1e9)', QUICK),
    ("rest-base", BAL, "if est[\"ok\"] else (self._rest(est), min(self.w_level, r))", "if est[\"ok\"] else (np.zeros(2), min(self.w_level, r))", QUICK),
    ("rest-fast", BAL, "(self._rest(est), min(self.w_level, r))", "(self._rest(est), r)", QUICK),
    ("coast-lag", BAL, "self.lag + 1 / self.omega\n        v = est", "self.lag\n        v = est", QUICK),
    ("coast-nolag", BAL, "self.lag + 1 / self.omega\n        v = est", "0.0\n        v = est", QUICK),
    ("coast-a", BAL, "a, x1 = self.a - rest, self.x1 - rest", "a, x1 = self.a, self.x1", QUICK),
    ("coast-T", BAL, "+ v * T + x1 * T * T / 3", "+ x1 * T * T / 3", QUICK),
    ("coast-x1", BAL, "+ v * T + x1 * T * T / 3", "+ v * T", QUICK),
    ("coast-v", BAL, ", v + x1 * T / 2", ", v", QUICK),
    ("rests-always", BAL, "return math.dist(self.a, self._rest(est)) <= G_MM / (1 + self.k) * REST_DEG * DEG", "return True", QUICK),
    ("rests-base", BAL, "math.dist(self.a, self._rest(est))", "math.hypot(*self.a)", QUICK),
    ("end-twice", MODES, "        if self.ending:\n            return\n", "", QUICK),
    ("end-nohome", MODES, "            self.policy.set_target(CENTRE)", "            pass", QUICK + EMU),
    ("wait-none", MODES, "        if t >= self.end_by or not", "        if True or not", QUICK + EMU),
    ("wait-forever", MODES, "        if t >= self.end_by or not", "        if not", QUICK),
    ("wait-blind", MODES, 'if t >= self.end_by or not est["ok"] or', "if t >= self.end_by or", QUICK),
    ("rest-pos", MODES, "return math.dist(pos, CENTRE) <= REST_MM and math", "return math", QUICK),
    ("rest-vel", MODES, "<= REST_MM and math.hypot(*vel) <= END_V", "<= REST_MM", QUICK),
    ("rest-lean", MODES, 'self.policy.coast({**est, "bias": self.lean})', "self.policy.coast(est)", QUICK),
    ("learn-none", MODES, "        self._learn(state[\"bias\"], dt)\n", "", QUICK),
    ("learn-uncapped", MODES, "        self.lean = self.lean * min(1.0, self.kf.b0 / max(math.hypot(*self.lean), 1e-9))\n", "", QUICK),
    ("learn-atonce", MODES, "* min(1.0, dt / self.learnt)", "* 1.0", QUICK),
    ("learn-short", MODES, "self.learnt = min(self.learnt + dt, LEARN_S)", "self.learnt = min(self.learnt + dt, 0.5)", QUICK),
    ("learn-endless", MODES, "self.learnt = min(self.learnt + dt, LEARN_S)", "self.learnt = self.learnt + dt", QUICK),
    ("lost-base", MODES, 'return {"ok": False, "bias": self.lean}', 'return {"ok": False}', QUICK),
    ("levelled-early", MODES, "self.levelled = self.levelling and self._rests(pose, state)", "self.levelled = self.levelling", QUICK),
    ("levelled-not-ending", MODES, "self.levelled = self.levelling and self._rests(pose, state)", "self.levelled = self._rests(pose, state)", QUICK + EMU),
    ("hold-no-page", HOLD, "(trial_over or (lost and not running))", "(trial_over)", QUICK + EMU),
    ("hold-at-once", HOLD, "return (lost, trial_over) if m.levelled else (False, False)", "return (lost, trial_over)", QUICK + EMU),
    ("hold-never", HOLD, "return (lost, trial_over) if m.levelled else (False, False)", "return (False, False)", QUICK + EMU),
    ("hold-lost-pose", HOLD, "isinstance(m, Balance) and h.lost is None)", "isinstance(m, Balance))", ["tests/test_real_modes_emu.py"]),
    ("meter-last", METER, "self.end = min(t, self.end)", "self.end = t", QUICK),
]


def passes(tests: list[str]) -> bool:
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *tests], capture_output=True).returncode == 0


def main() -> int:
    ids = [a for a in sys.argv[1:] if a != "--check"]
    todo = [m for m in M if not ids or m[0] in ids]
    for i, f, a, _, _ in todo:
        assert Path(f).read_text().count(a) == 1, (i, Path(f).read_text().count(a))
    if "--check" in sys.argv:
        print(len(todo), "mutants, each text there once")
        return 0
    if not passes(sorted({t for m in todo for t in m[4]})):
        print("the unchanged code fails: nothing judged")
        return 2
    alive = []
    for i, f, a, b, tests in todo:
        old = Path(f).read_text()
        Path(f).write_text(old.replace(a, b))
        try:
            killed = not passes(tests)
        finally:
            Path(f).write_text(old)
        print(i, "killed" if killed else "SURVIVED", flush=True)
        alive += [] if killed else [i]
    return 1 if alive else 0


sys.exit(main())
