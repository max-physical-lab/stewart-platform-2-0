"""Mutants of mode F (branch mode-path): each is written into the checkout, the tests that hold the line run on it, and the file is put back by a plain copy.
Exit 0: the tests are green as they stand and every mutant turns them red.

    uv run python review-scripts/path/mutants.py [ID ...]      (--check: only that every text is there once; --part=I/N: every Nth from I on)
"""

import subprocess
import sys
from pathlib import Path

BAL, REF, TESTS, PLAY, JUDGE, MARKS, SCORE, HUB, REPORT = (
    "control/balancer.py",
    "control/reference.py",
    "control/balltests.py",
    "host/session/ballplay.py",
    "host/base/balljudge.py",
    "host/base/ballmarks.py",
    "host/base/tracking.py",
    "host/served/realmodes.py",
    "bench/ballrun.py",
)
LAW = ["tests/test_balance_reference.py", "tests/test_pointplan.py", "tests/test_ballplay.py"]
PATHS = ["tests/test_balance_reference.py", "tests/test_balltests.py"]
VERDICT = ["tests/test_balljudge.py", "tests/test_ballrun.py", "tests/test_ball_ladder.py"]
EMU = ["tests/test_balltest_emu.py"]
M = [  # (id, file, text, what it becomes, tests)
    ("law-t0", BAL, "path, float(t0), False\n", "path, 0.0, False\n", LAW),
    ("law-due", BAL, "path, float(t0), False\n", "path, float(t0), True\n", LAW),
    ("law-end", BAL, "        self.r = path.at(path.duration)[0]\n", "", LAW),
    (
        "law-path-due",
        BAL,
        "isinstance(self.way, Path) and not self.way_due else",
        "isinstance(self.way, Path) else",
        LAW,
    ),
    (
        "law-path-any",
        BAL,
        "return self.way if isinstance(self.way, Path) and not",
        "return self.way if self.way is not None and not",
        LAW,
    ),
    ("law-goal", BAL, "return self.r if self.path is None else", "return self.r if True else", LAW),
    ("law-goal-t0", BAL, "self.path.at(t - self.way_t0)[0]", "self.path.at(t)[0]", LAW),
    ("law-expiry", BAL, "if self.way is not None and t - self.way_t0 > self.way.duration:", "if False:", LAW),
    ("law-expiry-early", BAL, "t - self.way_t0 > self.way.duration:", "t - self.way_t0 > self.way.duration / 2:", LAW),
    ("law-expiry-walked", BAL, "None, None if self.way.thrown else self.way", "None, None", LAW),
    ("law-expiry-thrown", BAL, "None, None if self.way.thrown else self.way", "None, self.way", LAW),
    (
        "law-thrown-path",
        BAL,
        "        self.walked = self.thrown = None\n\n    @property",
        "        self.walked = None\n\n    @property",
        LAW,
    ),
    (
        "law-thrown-target",
        BAL,
        "self.r, self.way_due, self.thrown = r, True, None",
        "self.r, self.way_due = r, True",
        LAW,
    ),
    (
        "law-throw-path",
        BAL,
        "        if self.way_due and self.thrown is not None:",
        "        if self.way_due and self.thrown is not None and self.path is None and not isinstance(self.way, Path):",
        LAW,
    ),
    (
        "law-lost-path",
        BAL,
        'if not est["ok"] and (self.path is None or t - self.way_t0 > self.path.duration):',
        'if not est["ok"]:',
        LAW,
    ),
    (
        "law-lost-way",
        BAL,
        'if not est["ok"] and (self.path is None or t - self.way_t0 > self.path.duration):',
        "if False:",
        LAW,
    ),
    ("law-lost-ended", BAL, "(self.path is None or t - self.way_t0 > self.path.duration)", "self.path is None", LAW),
    ("law-noplan", BAL, "            self.way = None\n            return\n", "            return\n", LAW),
    (
        "law-rest-band",
        BAL,
        "        if way is None:\n            e = at_rest",
        "        if True:\n            e = at_rest",
        LAW,
    ),
    ("law-lead-lag", BAL, "way.at(tau + self.lag + n / self.omega)", "way.at(tau + n / self.omega)", LAW),
    ("law-lead-stage", BAL, "way.at(tau + self.lag + n / self.omega)", "way.at(tau + self.lag)", LAW),
    ("law-speed", BAL, "            r, rd = way.at(tau)[:2]\n", "            r = way.at(tau)[0]\n", LAW),
    ("law-check-tilt", BAL, "check(path, self.a_cap,", "check(path, 1e9,", LAW),
    ("law-check-rate", BAL, "self.a_cap, self.w_cap, self.dw, reach)", "self.a_cap, 1e9, self.dw, reach)", LAW),
    ("law-check-dw", BAL, "self.w_cap, self.dw, reach)", "self.w_cap, 1e9, reach)", LAW),
    ("law-check-reach", BAL, "self.w_cap, self.dw, reach)", "self.w_cap, self.dw)", LAW),
    ("ref-shrink", REF, "np.minimum(np.minimum(t, left) / self.ramp, 1.0)", "np.minimum(t / self.ramp, 1.0)", PATHS),
    ("ref-grow", REF, "np.minimum(np.minimum(t, left) / self.ramp, 1.0)", "np.minimum(left / self.ramp, 1.0)", PATHS),
    ("ref-ds-sign", REF, "np.copysign(140.0, left - t)", "140.0", PATHS),
    ("ref-ds", REF, "_plane(ds * p + s * v)", "_plane(s * v)", PATHS),
    ("ref-dds", REF, "dds * p + 2 * ds * v", "2 * ds * v", PATHS),
    ("ref-cross", REF, "dds * p + 2 * ds * v", "dds * p + ds * v", PATHS),
    ("ref-clamp", REF, "np.minimum(np.maximum(tau, 0.0), self.duration)", "np.asarray(tau, float)", PATHS),
    ("ref-turn", REF, "cmath.rect(size, turn)", "cmath.rect(size, 0.0)", PATHS),
    ("ref-size", REF, "return {k: c / far for", "return {k: c for", PATHS),
    ("ref-seed", REF, "rng = random.Random(seed)", "rng = random.Random(0)", PATHS),
    ("ref-one-way", REF, "for k in (n, -n)]", "for k in (n, n + TURNS)]", PATHS),
    ("ref-times", REF, "0 < 2 * self.ramp <= self.duration", "0 < self.ramp <= self.duration", PATHS),
    ("ref-check-off", REF, "        if most[name] > cap:", "        if False:", PATHS),
    ("ref-check-mean", REF, "float(np.hypot(*x.T).max()) for name", "float(np.hypot(*x.T).mean()) for name", PATHS),
    ("lvl-turn", TESTS, "turn = rng.uniform(0, 2 * math.pi)", "turn = 0.0", PATHS),
    ("lvl-drawn", TESTS, "SECS, level.drawn, turn)", "SECS, 0, turn)", PATHS),
    (
        "lvl-secs",
        TESTS,
        "return Program(test, seed, SECS, path=path(",
        "return Program(test, seed, SECS - 1, path=path(",
        PATHS,
    ),
    ("lvl-tape", TESTS, 'tuple(d.get("off_mm", OFF_MM))', 'tuple(d["off_mm"])', PATHS),
    ("play-check", PLAY, "            policy.check_path(program.path, REACH_MM)", "            pass", LAW),
    ("play-reach", PLAY, "check_path(program.path, REACH_MM)", "check_path(program.path, 1e9)", LAW),
    ("play-targets", PLAY, "if not isinstance(policy, Targets) or", "if", LAW),
    ("play-pushes", PLAY, "(program.pushes and not isinstance(policy, Throws))", "False", LAW),
    ("play-set", PLAY, "            self.law.set_path(self.program.path, t)", "            pass", LAW),
    ("play-t0", PLAY, "self.law.set_path(self.program.path, t)", "self.law.set_path(self.program.path, 0.0)", LAW),
    ("score-sign", SCORE, "path.at(t - lag)", "path.at(t + lag)", VERDICT),
    ("score-once", SCORE, "    for _ in range(8):", "    for _ in range(1):", VERDICT),
    ("score-long", SCORE, "        if abs(lag) > LAG_S:\n            break\n", "", VERDICT),
    ("score-none", SCORE, "round(1e3 * lag) if abs(lag) <= LAG_S else None", "round(1e3 * min(lag, LAG_S))", VERDICT),
    ("score-mean", SCORE, "np.sqrt(np.mean(off**2))", "np.mean(off)", VERDICT),
    ("score-when", SCORE, "t[off.argmax()]", "t[-1]", VERDICT),
    ("judge-limit", MARKS, "value is not None and value <= limit", "value is not None", VERDICT),
    ("judge-first", JUDGE, "yield _check(name, of[0].get", "yield _check(name, marks[0].get", VERDICT),
    ("judge-said", JUDGE, "' ' + f['limit'] if 'limit' in f else ''", "''", VERDICT),
    ("judge-marks", MARKS, "    if p.path is not None:\n", "    if False:\n", VERDICT),
    ("judge-behind", MARKS, "'behind' if ms >= 0 else 'ahead'", "'behind'", VERDICT),
    (
        "report-told",
        REPORT,
        "led = t < min((m[0] for m in marks if m[0] > t0), default=math.inf)",
        "led = t > -1.0",
        VERDICT,
    ),
    (
        "report-path",
        REPORT,
        "if kept is None else goals_of(kept, t, moves)",
        "if True else goals_of(kept, t, moves)",
        EMU,
    ),
    ("report-void", REPORT, 'if "path" in v and v["void"] is None]', 'if "path" in v]', VERDICT),
    ("hub-check", HUB, "                ballplay.check(p.request.test, mode.policy)", "                pass", EMU),
]


def run(tests: list[str]) -> int:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *tests], capture_output=True
    ).returncode


def main() -> int:
    ids = [a for a in sys.argv[1:] if not a.startswith("--")]
    todo = [m for m in M if not ids or m[0] in ids]
    if part := next((a.removeprefix("--part=") for a in sys.argv if a.startswith("--part=")), None):
        i, n = map(int, part.split("/"))
        todo = todo[i::n]
    for name, path, old, _, _ in todo:
        if (n := Path(path).read_text().count(old)) != 1:
            print(f"{name}: its text is in {path} {n} times")
            return 2
    if "--check" in sys.argv:
        print(len(todo), "mutants, each text there once")
        return 0
    for tests in {tuple(m[4]) for m in todo}:
        if rc := run(list(tests)):
            print(f"the unchanged code fails {tests}: rc {rc}")
            return 2
    left = []
    for name, path, old, new, tests in todo:
        f = Path(path)
        text = f.read_text()
        try:
            f.write_text(text.replace(old, new))
            rc = run(tests)
        finally:
            f.write_text(text)
        print(name, {0: "SURVIVED", 1: "killed"}.get(rc, f"NOT JUDGED (rc {rc})"), flush=True)
        left += [name] * (rc != 1)
    print(f"{len(todo) - len(left)} of {len(todo)} killed; left: {left}")
    return 1 if left else 0


if __name__ == "__main__":
    raise SystemExit(main())
