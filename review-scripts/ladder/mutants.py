"""Mutants of the ladder of mode F past its sixth level (branch path-ladder): each is written into the checkout, the tests that hold the line run on it, and
the file is put back by a plain copy. Exit 0: the tests are green as they stand and every mutant turns them red.

    uv run python review-scripts/ladder/mutants.py [ID ...]      (--check: only that every text is there once; --part=I/N: every Nth from I on)
"""

import subprocess
import sys
from pathlib import Path

BAL, REF, TESTS, PLAY, MARKS, LADDER, REPORT, LIMITS = (
    "control/balancer.py",
    "control/reference.py",
    "control/balltests.py",
    "host/session/ballplay.py",
    "host/base/ballmarks.py",
    "evals/balltests.py",
    "bench/ballrun.py",
    "evals/pathlimits.py",
)
GEN = ["tests/test_balance_reference.py"]
TABLE = ["tests/test_balltests.py"]
JUDGE = ["tests/test_balljudge.py"]
FIG = ["tests/test_balljudge.py", "tests/test_ball_ladder.py", "tests/test_ballrun.py"]
PLAYED = ["tests/test_ballplay.py"]
LIM = ["tests/test_pathlimits.py"]
M = [  # (id, file, text, what it becomes, tests)
    ("law-cap", BAL, "check(path, self.a_cap, reach)", "check(path, 2 * self.a_cap, reach)", GEN),
    ("law-reach", BAL, "check(path, self.a_cap, reach)", "check(path, self.a_cap, 2 * reach)", GEN),
    ("law-nocheck", BAL, "        check(path, self.a_cap, reach)\n", "        pass\n", GEN),
    ("gen-mid", REF, "(t - c.at) / c.over + 0.5", "(t - c.at) / c.over", GEN),
    ("gen-ds", REF, "ds / c.over, dds / c.over**2", "ds, dds / c.over**2", GEN),
    ("gen-dds", REF, "ds / c.over, dds / c.over**2", "ds / c.over, dds / c.over", GEN),
    ("gen-v", REF, "v + ds * q + s * qv", "v + s * qv", GEN),
    ("gen-a", REF, "a + dds * q + 2 * ds * qv + s * qa", "a + dds * q + ds * qv + s * qa", GEN),
    ("gen-kicked", REF, "for k in self.kicks if kicked else ():", "for k in self.kicks:", GEN),
    ("gen-kick-until", REF, "np.where((x > 0) & (x < 1), k.vx", "np.where(x > 0, k.vx", GEN),
    ("gen-kick-p", REF, "(-5 + 9 * x - 4 * x * x)", "(-5 + 9 * x - 5 * x * x)", GEN),
    ("gen-kick-v", REF, "(-20 + 45 * x - 24 * x * x)", "(-20 + 45 * x - 25 * x * x)", GEN),
    ("gen-kick-a", REF, "by / k.over * x * x", "by * x * x", GEN),
    ("gen-back-way", REF, "((-k, x, y) for k, x, y in now.terms)", "((k, x, y) for k, x, y in now.terms)", GEN),
    ("gen-back-at", REF, "now.lap, -2 * at), now.lap)", "now.lap, -at), now.lap)", GEN),
    ("gen-stop-on", REF, "_later(now.terms, now.lap, at - until)", "now.terms", GEN),
    ("gen-stop-at", REF, "2j * math.pi * k * at / now.lap", "2j * math.pi * k * (at + 0.1) / now.lap", GEN),
    ("gen-last", REF, "return self.changes[-1] if self.changes else self", "return self", GEN + TABLE),
    ("gen-tape-changes", REF, "for c in d.get(\"changes\", ()))", "for c in ())", GEN),
    ("gen-tape-kicks", REF, "for k in d.get(\"kicks\", ()))", "for k in ())", GEN),
    ("gen-finite", REF, "for c in (self, *self.changes):\n            if not", "for c in (self,):\n            if not", GEN),
    ("gen-round", REF, "not round(most[name], 2) <= cap", "not most[name] <= cap", TABLE),
    ("gen-over", REF, "h.over >= OVER_S", "h.over > 0", GEN),
    ("gen-on-path", REF, "0 <= h.at <= self.duration and h.over", "h.over", GEN),
    ("gen-nan", REF, "not round(most[name], 2) <= cap", "round(most[name], 2) > cap", GEN),
    ("tab-every", TESTS, "HANDLE_EVERY_S = 4.0", "HANDLE_EVERY_S = 5.0", TABLE),
    ("tab-rest", TESTS, "at + REST_ON_WAY_S, level.over", "at + 1.0, level.over", TABLE),
    ("tab-next", TESTS, "level.to[n % len(level.to)]", "level.to[0]", TABLE),
    ("tab-lap", TESTS, "out.change(at, level.over, c.terms, c.lap)", "out.change(at, level.over, c.terms, out.lap)", TABLE + GEN),
    ("tab-speed", TESTS, "round(level.speed * f(bearing), 1)", "round(0.9 * level.speed * f(bearing), 1)", TABLE),
    ("tab-bearing", TESTS, "            bearing = rng.uniform(0, 2 * math.pi)", "            bearing = turn", TABLE),
    ("tab-round-do", TESTS, 'level.shape == "circle" and not level.do', 'level.shape == "circle"', TABLE),
    ("tab-round-shape", TESTS, 'level.shape == "circle" and not level.do', "not level.do", TABLE),
    ("play-told", PLAY, "            self.pushed(t, (kicks[self.m].vx, kicks[self.m].vy))\n", "", PLAYED),
    ("play-when", PLAY, "kicks[self.m].at <= t - self.t0", "kicks[self.m].at - 0.5 <= t - self.t0", PLAYED),
    ("mark-from", MARKS, "xy - path.at(t, kicked=False)[0]", "xy - path.at(t)[0]", JUDGE),
    ("mark-centre", MARKS, "xy - path.at(t, kicked=False)[0]", "xy - CENTRE", JUDGE),
    ("mark-void", MARKS, "return Asked([*pushes, *marks], {\"path\": score, **_given(pushes)}, void)", "return Asked([*pushes, *marks], {\"path\": score, **_given(pushes)})", JUDGE),
    ("mark-none", MARKS, "return Asked([*pushes, *marks],", "return Asked([*marks],", JUDGE),
    ("mark-until", MARKS, "[k.at - k.over for k in path.kicks[1:]]", "[p.secs for k in path.kicks[1:]]", JUDGE),
    ("order-change", MARKS, "(c.at - c.over / 2, {\"change\": n})", "(c.at + 5.0, {\"change\": n})", JUDGE),
    ("prec-sort", MARKS, "rounds = sorted((speed,", "rounds = list((speed,", FIG),
    ("prec-first", MARKS, "rounds[over - 1] if over else (0.0, 0.0)", "rounds[over - 1]", FIG),
    ("prec-frac", MARKS, "(mm - r0) / (r1 - r0)", "(mm - r0) / r1", FIG),
    ("prec-atleast", MARKS, "'at least ' if x['at_least'] else ''", "''", FIG),
    ("prec-least", MARKS, 'round(rounds[-1][0]), "at_least": True', 'round(rounds[-1][0]), "at_least": False', FIG),
    ("prec-rail", MARKS, 'math.inf if v["rail"]["contacts"] else v["path"]["rms_mm"]', 'v["path"]["rms_mm"]', FIG),
    ("prec-void", MARKS, 'speed is not None and v["void"] is None and', "speed is not None and", FIG),
    ("prec-none", MARKS, ' and v["path"]["rms_mm"] is not None:', ":", FIG),
    ("prec-median", MARKS, "float(np.median(of))", "max(of)", FIG),
    ("report-prec", REPORT, '        "precision": precision(verdicts),\n', '        "precision": [],\n', FIG),
    ("ladder-levels", LADDER, 'for row in out["levels"] for v in row["verdicts"]', 'for row in out["levels"][:1] for v in row["verdicts"]', FIG),
    ("ladder-prec", LADDER, 'for x in these if x["precision"]]', "for x in ()]", FIG),
    ("report-order", REPORT, "key=lambda test: (test[0], int(test[1:]))", "key=None", FIG),
    ("lim-rate", LIMITS, "float(w) / law.limits.rate_at(a, 0.0)", "float(w) / 1.2 / law.limits.rate_at(a, 0.0)", LIM),
    ("lim-board", LIMITS, "BOARD_DEG_S = 74.3", "BOARD_DEG_S = 80.0", LIM),
    ("lim-cone", LIMITS, "cone = float(tilt.max()) / law.a_cap", "cone = float(tilt.max()) / law.a_cap / 1.1", LIM),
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
