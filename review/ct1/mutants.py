"""Reader 1's faults, one at a time: which the tests see. mutants.py I/K [all]"""
import pathlib
import subprocess
import sys

E = pathlib.Path("rtcore/crates/sp2-core/src/engine")
T, M, CC, R, ST = E / "tube.rs", E / "modes.rs", E / "crank_check.rs", E / "region.rs", E / "tick/stream.rs"
ALL = [
    ("A the bound dropped while the filter is held (free only with one target)", T, "free: self.direct,", "free: self.direct && self.len == 1,", 1),
    ("B held only while the cone's word stands", T, "            self.direct &= !holds;", "            self.direct &= !holds && self.in_force;", 1),
    ("C past a corner, held only while the cone's word stands", T, "        self.direct &= lo == from;", "        self.direct &= lo == from && self.in_force;", 1),
    ("D past a corner, never let go once the word has ended", T, "        self.direct &= lo == from;", "        self.direct &= lo == from || !self.in_force;", 1),
    ("E let go to the latest only from a chain of two", T, "            self.direct &= !holds;", "            self.direct &= !holds || last >= 2;", 1),
    ("F let go asks the turn, not the corner", T, "        let holds = self.chord_holds(f, dt, last);", "        let holds = self.turn_ok(f, dt, last);", 1),
    ("G let go asks the corner, not the turn", T, "        self.turn_ok(f, dt, j)\n            && (1..j)", "        (self.direct || self.turn_ok(f, dt, j))\n            && (1..j)", 1),
    ("H a held filter says the age of the newest target", T, "        self.aimed_rx_s = self.rx_s[lo];", "        self.aimed_rx_s = if self.direct { rx_s } else { self.rx_s[lo] };", 1),
    ("I the queue is rebuilt while it holds two", T, "            if self.len == 1 {\n                (self.pts[1]", "            if self.len <= 2 {\n                (self.pts[1]", 1),
    ("J a stream that starts again stays held", T, "        self.outside = false;\n        self.direct = false;", "        self.outside = false;", 1),
    ("K a held filter back in the cone is asked again whether it may stop there", T, "(self.direct || near(&f.x)", "(self.direct && self.len == 1 || near(&f.x)", 1),
    ("L a turn may use the whole ball", T, "self.margin * (E_MM - self.aim_mm)", "self.margin * E_MM", 1),
    ("M a way behind the filter is as quick as one ahead", M, "let v0 = v_along.max(0.0);", "let v0 = v_along.abs();", 1),
    ("N a way behind the filter costs no time to turn round (time from rest, no speed)", M, "let v0 = v_along.max(0.0);", "let v0 = v_along.min(0.0).abs();", 1),
    ("O the word's end is not told to the tube", ST, "            self.tube.certify(region);\n", "", 1),
    ("P twice the room off the cone", CC, "map(|now| now.max(AIM_MM))", "map(|now| now.max(2.0 * AIM_MM))", 1),
    ("Q the stop's end is not asked for the room", CC, "            map.off_region(&self.x)?\n                .max(map.off_region(&self.straight_stop())?),", "            map.off_region(&self.x)?,", 1),
    ("R a look while held counts the chain from the last target only", T, "            self.pts[0] = region.nearest(x);\n        }\n        self.push", "            self.pts[0] = self.pts[1];\n        }\n        self.push", 1),
    ("S the last target there is lost when the first off it comes", T, "                (self.pts[1], self.rx_s[1]) = (self.pts[0], self.rx_s[0]);\n                self.len = 2;", "                self.len = 1;", 1),
    ("T the farthest vertex tried first is taken unasked", T, "            if self.chord_holds(f, dt, mid) {", "            if self.direct || self.chord_holds(f, dt, mid) {", 1),
]
what = sys.argv[1].split("/")
i, k = int(what[0]), int(what[1])
only = sys.argv[2] if len(sys.argv) > 2 else ""
quick = ["--lib", "--test", "cone_exit", "--test", "tube_region", "--test", "tube_follow", "--test", "region_ends", "--test", "command_age", "--test", "cone_ball"]
for n, (name, path, a, b, count) in enumerate(ALL):
    if n % k != i or only and name[0] not in only:
        continue
    was = path.read_text()
    assert was.count(a) == count, (name, was.count(a))
    path.write_text(was.replace(a, b))
    run = subprocess.run(["sh", "tools/rust-test.sh", "--no-fail-fast", "-p", "sp2-core", *quick], capture_output=True, text=True)
    path.write_text(was)
    out = run.stdout + run.stderr
    red = sorted({ln.split()[1] for ln in out.splitlines() if ln.startswith("test ") and ln.endswith("FAILED")})
    print(f"{'seen' if red else 'NOT BUILT' if 'could not compile' in out else 'SURVIVED' if run.returncode == 0 else f'rc {run.returncode}'}: {name}: {red}", flush=True)
    if not red and run.returncode:
        print("\n".join(ln for ln in out.splitlines() if ln.startswith("error"))[:600], flush=True)
