"""One change at a time in the lines that take the filter into, through and out of the cone, each against the core's tests: which ones they see.
mutants_trans.py K N (every N-th from K) | check | apply NAME"""
import atexit, os, pathlib, shutil, subprocess, sys, tempfile
if sys.argv[1] not in ("check", "apply"):  # in a copy of its own: groups run side by side, and none touches the checkout
    own = pathlib.Path(tempfile.mkdtemp(prefix="cbl-mut-"))
    atexit.register(shutil.rmtree, own, True)
    shutil.copytree(".", own / "r", symlinks=True, ignore=shutil.ignore_patterns(".git", "target", "node_modules", ".venv", "test-results", "out"))
    os.chdir(own / "r")
    os.environ.update(CARGO_BUILD_JOBS="2", RUST_TEST_THREADS="2")
R = pathlib.Path("rtcore/crates/sp2-core/src")
CC, TB, RG, SW, ST, BR, TK, LM, MD = (R / p for p in ("engine/crank_check.rs", "engine/tube.rs", "engine/region.rs", "safety/switch.rs", "engine/tick/stream.rs", "engine/tick/brake.rs", "engine/tick.rs", "engine/limits.rs", "engine/modes.rs"))
M = [
    ("a reset leaves it free", TB, "        self.outside = false;\n        self.direct = false;\n", "        self.outside = false;\n"),
    ("it stays free out of the cone", TB, "            self.len = 2;\n            self.direct = false;\n", "            self.len = 2;\n"),
    ("the chain out starts where the filter stands", TB, "self.pts[0] = region.nearest(x);", "self.pts[0] = *x;"),
    ("the chain out leaves the last target in the cone out", TB, "            self.pts[0] = region.nearest(x);\n            self.len = 2;\n", "            self.pts[0] = region.nearest(x);\n            self.len = 1;\n"),
    ("the last target's age is lost on the way out", TB, "(self.pts[1], self.rx_s[1]) = (self.pts[0], self.rx_s[0]);", "(self.pts[1], self.rx_s[1]) = (self.pts[0], rx_s);"),
    ("free in a cone not in force", TB, "self.region.filter(|_| self.in_force).is_some_and(inside)", "self.region.is_some_and(inside)"),
    ("any cone is the coordinates' cone", TB, "region.is_some() && region == self.region;", "region.is_some();"),
    ("targets 0.75 mm off count as in it", TB, "region.dist(target) <= SAME_MM", "region.dist(target) <= self.aim_mm"),
    ("the check is free only in force", TB, "free: self.direct,", "free: self.direct && self.in_force,"),
    ("a new cone is taken in motion", ST, "                && !self.pose_filter.is_moving()\n", ""),
    ("a new cone is taken before the chain's end", ST, "                && self.tube.caught_up())", "                )"),
    ("the drives off leave the cone", ST, "if board.is_some_and(|b| b != BoardState::On) {", "if board.is_some_and(|b| b != BoardState::On) && false {"),
    ("a Stop leaves the cone", TK, "                self.trim.frozen = true;\n                self.stream.region = None;\n", "                self.trim.frozen = true;\n"),
    ("a Hold leaves the cone", TK, "            EngineCmd::Hold => {\n                self.stream.region = None;\n", "            EngineCmd::Hold => {\n"),
    ("a move leaves the cone", TK, "                self.stream.expired = false;\n                self.stream.region = None;\n", "                self.stream.expired = false;\n"),
    ("a plan of another spacing is followed", CC, "kept.filter(|_| at_rest || self.plan_dt == h)", "kept.filter(|_| at_rest || self.plan_dt > 0.0)"),
    ("a brake forgets the target", CC, "                after.tgt = self.tgt;\n", ""),
    ("out of reach: the chain stays", ST, "            self.tube.reset(&self.setpoint);\n", ""),
    ("a dropped trim leaves the chain", BR, "                        self.tube.reset(&p);\n", ""),
    ("a dropped trim leaves the plan", BR, "                        self.pose_filter.plan_tgt = None;\n", ""),
    ("no speed limit in the cone", LM, "speed: V_G,", "speed: f64::INFINITY,"),
    ("the next stream keeps the cone's gains", ST, "            self.pose_filter\n                .follow_with(region.and_then(|r| r.gains(&self.ik)));\n", ""),
    ("a new stream starts out of its cone", TB, "        self.in_force = region.is_some();\n        self.rho", "        self.in_force = false;\n        self.rho"),
    ("a start keeps the last stream's cranks", MD, "        self.tgt = [f64::NAN; LEGS];\n        self.hist = None;\n        self.plan_tgt = None;\n", "        self.tgt = [f64::NAN; LEGS];\n        self.plan_tgt = None;\n"),
    ("a source switch keeps the ramp's speed", SW, "                self.off = Some(d);\n                self.v = None;\n", "                self.off = Some(d);\n"),
]
def swap(path, old, new, what):
    was = path.read_text()
    assert was.count(old) == 1, (what, was.count(old))
    path.write_text(was.replace(old, new))
    return was
if sys.argv[1] in ("check", "apply"):
    for what, path, old, new in M:
        if sys.argv[1] == "check" or what == sys.argv[2]:
            was = swap(path, old, new, what)
            if sys.argv[1] == "check": path.write_text(was)
    print(len(M), "fit"); sys.exit()
k, n = int(sys.argv[1]), int(sys.argv[2])
for at, (what, path, old, new) in enumerate(M):
    if at % n != k:
        continue
    was = swap(path, old, new, what)
    r = subprocess.run(["sh", "tools/rust-test.sh", "--release", "-p", "sp2-core", "--no-fail-fast"], capture_output=True, text=True)
    path.write_text(was)
    out = r.stdout + r.stderr
    red = [l.split()[1] for l in out.splitlines() if l.startswith("test ") and l.endswith("FAILED")]
    built = "test result:" in out
    print(f"{'NOT BUILT' if not built else 'killed' if red else 'SURVIVED'} | {what} | rc {r.returncode} | {' '.join(red)}", flush=True)
    if not built:
        print(out[-1500:], flush=True)
