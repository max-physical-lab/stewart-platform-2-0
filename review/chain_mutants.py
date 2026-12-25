"""Mutants of the way out of the cone and of the price of a turn: which the tests see. mutants.py I/K"""
import pathlib
import subprocess
import sys

E = pathlib.Path("rtcore/crates/sp2-core/src/engine")
T, M, CC = E / "tube.rs", E / "modes.rs", E / "crank_check.rs"
ALL = [
    ("held only for one tick", T, "            self.direct &= !holds;", "            self.direct = false;", 1),
    ("let go at once", T, "        self.direct &= lo == from;", "        self.direct = false;", 1),
    ("never let go past a corner", T, "        self.direct &= lo == from;\n", "", 1),
    ("never let go to the latest", T, "            self.direct &= !holds;\n", "", 1),
    ("the queue forgotten each tick", T, "            if self.len == 1 {\n                (self.pts[1]", "            {\n                (self.pts[1]", 1),
    ("the start not moved on", T, "            self.pts[0] = region.nearest(x);\n        }\n        self.push", "        }\n        self.push", 1),
    ("the start at the filter", T, "            self.pts[0] = region.nearest(x);", "            self.pts[0] = *x;", 1),
    ("cut while held", T, "        if !self.direct {\n            self.advance(x);\n            self.rejoin(f, dt);\n        }", "        self.advance(x);\n        self.rejoin(f, dt);", 1),
    ("cut by a look while held", T, "        if !self.direct {\n            self.advance(x);\n        }\n        let chain", "        self.advance(x);\n        let chain", 1),
    ("the time of the last target kept", T, "(self.pts[1], self.rx_s[1]) = (self.pts[0], self.rx_s[0]);", "self.pts[1] = self.pts[0];", 1),
    ("dir not a unit", T, "from_fn(|i| c[i] / dist)", "from_fn(|i| c[i] * dist)", 1),
    ("turn share +10 %", T, "TURN_SHARE: f64 = 1.0", "TURN_SHARE: f64 = 1.1", 1),
    ("turn share -10 %", T, "TURN_SHARE: f64 = 1.0", "TURN_SHARE: f64 = 0.9", 1),
    ("an axis the other way skipped", M, "active[i] && dir[i].abs() > 1e-12", "active[i] && dir[i] > 1e-12", 1),
    ("an axis the other way backward", M, "lim[i] * scale[i] / dir[i].abs()", "lim[i] * scale[i] / dir[i]", 1),
    ("time formula +10 %", M, "v0 * v0 + 2.0 * a * dist", "v0 * v0 + 2.2 * a * dist", 1),
    ("the longest spacing", M, "Some((lo, _)) => lo.min(dt)", "Some((lo, _)) => lo.max(dt)", 1),
]
i, k = map(int, sys.argv[1].split("/"))
for n, (what, path, a, b, count) in enumerate(ALL):
    if n % k != i:
        continue
    was = path.read_text()
    assert was.count(a) == count, (what, was.count(a))
    path.write_text(was.replace(a, b))
    run = subprocess.run(["sh", "tools/rust-test.sh", "--no-fail-fast", "-p", "sp2-core", "--lib", "--test", "cone_exit", "--test", "tube_region"], capture_output=True, text=True)
    path.write_text(was)
    out = run.stdout + run.stderr
    red = sorted({ln.split()[1] for ln in out.splitlines() if ln.startswith("test ") and ln.endswith("FAILED")})
    print(f"{'seen' if red else 'NOT BUILT' if 'could not compile' in out else 'SURVIVED' if run.returncode == 0 else f'rc {run.returncode}'}: {what}: {red}", flush=True)
