"""#2035: each mutant on its own, against the tests that must see it. Only in a throwaway checkout of a queued run or a cloud machine (it commits and resets there)."""
import subprocess, sys
from pathlib import Path
root = Path.cwd()
if sys.argv[1:] not in (["check"], ["cloud"]) and not str(root.resolve()).startswith("/private/tmp/sp2-run-"): sys.exit(f"not in a run's own checkout: {root}")
E, R = "rtcore/crates/sp2-core/src/engine/", "host/served/rtrun.py"
PY = ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_cal_sync.py"]
RS = ["sh", "tools/rust-test.sh", "-p", "sp2-core"]
MUTANTS = [
    ("(none: this line must say SURVIVED)", PY, R, "", ""),
    ("told whenever a bit differs, as before", PY, R, "not same_zeros(cur, self._last_cal)", "cur != self._last_cal"),
    ("never told again once told", PY, R, "not same_zeros(cur, self._last_cal)", "self._last_cal is None"),
    ("zeros that creep are never told", PY, R, "cur if tell else self._last_cal, cal", "cur, cal"),
    ("lost zeros are not told again", PY, R, " or CAL_ZERO in self._unheard\n", "\n"),
    ("a change under two counts is none", PY, "host/link/calmodel.py", "<= COUNT / 2", "<= COUNT * 2"),
    ("one leg within is enough", PY, "host/link/calmodel.py", "bool(np.all(", "bool(np.any("),
    ("a change downward is none", PY, "host/link/calmodel.py", "np.abs(np.subtract(a, b))", "np.subtract(b, a)"),
    ("no zeros are any zeros", PY, "host/link/calmodel.py", "a == b or (a is not None and b is not None and ", "a == b or (a is None or b is None or "),
    ("(none: this line must say SURVIVED)", RS, R, "", ""),
    ("a drop forgets the zeros, as before", RS, E + "trim.rs", "            self.vel = None;\n            self.freeze();\n            self.dropped", "            self.vel = None;\n            self.cal = None;\n            self.dropped"),
    ("a drop forgets the zeros and freezes", RS, E + "trim.rs", "            self.freeze();\n", "            self.freeze();\n            self.cal = None;\n"),
    ("a drop does not freeze: the held plate is trimmed again", RS, E + "trim.rs", "            self.freeze();\n", ""),
    ("a drop keeps the ramp's speed", RS, E + "trim.rs", "            self.vel = None;\n            self.freeze();\n", "            self.freeze();\n"),
    ("a stream does not thaw a dropped trim", RS, E + "tick.rs", "                self.trim.frozen = false;\n                self.take_stream();", "                self.take_stream();"),
    ("a trajectory's drop leaves none", RS, E + "tick/brake.rs", "        self.trim.cur = Some(cur);\n", "        let _ = cur;\n"),
]
for name, _, path, old, new in MUTANTS: assert not old or (root / path).read_text().count(old) == 1, (name, (root / path).read_text().count(old))
if sys.argv[1:] == ["check"]: print("all", len(MUTANTS), "apply"); sys.exit()
git = lambda *a: subprocess.run(["git", "-c", "user.name=mut", "-c", "user.email=mut@localhost", *a], check=True, capture_output=True, text=True)
head = git("rev-parse", "HEAD").stdout.strip()
for name, cmd, path, old, new in MUTANTS:
    if old:
        f = root / path; f.write_text(f.read_text().replace(old, new)); git("commit", "-qnam", "mutant")
    r = subprocess.run(cmd, capture_output=True, text=True)
    lines = (r.stdout + r.stderr).splitlines()
    hit = [l for l in lines if l.startswith("FAILED") or l.endswith("... FAILED") or (" FAIL " in l and "::" in l)]
    print("SURVIVED" if r.returncode == 0 else "KILLED" if hit else f"RC{r.returncode}", "", name, " <- ", (f"{len(hit)}: " + hit[0] if hit else " | ".join(lines[-3:]))[:260], flush=True)
    git("reset", "-q", "--hard", head)
