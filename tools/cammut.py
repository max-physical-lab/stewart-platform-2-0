"""Each mutant of the change on its own, against the tests that are to see it; then the new tests on the code before it. A line each: KILLED or SURVIVED."""
import shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
root = Path(__file__).resolve().parents[1]
U, T = "vision/uvc.py", ["tests/test_uvc.py"]
J, K, E, D, P, M = "host/base/balljudge.py", "host/base/ballmarks.py", "host/safety/trialmeter.py", "host/session/modes.py", "bench/ballrun.py", "host/served/realmodes.py"
A, B, C, F, G = ["tests/test_balljudge.py"], ["tests/test_trialmeter.py"], ["tests/test_ball_score.py"], ["tests/test_trial_finish.py"], ["tests/test_ballrun.py"]
S, N, V, W = "vision/camd_seconds.py", ["tests/test_camd_uds.py"], "vision/sensor.py", ["tests/test_vision_sensor.py"]
I, Q, O, R = "vision/camd.py", "vision/camd_uds.py", ["tests/test_camd_life.py"], "vision/remote.py"
MUTANTS = [
    ("(none: this line must say SURVIVED)", U, [], [*O, *N, *T]),
    ("an opening that fails does not end camd", I, [('            self._die(gen, repr(e))\n            return {"ok": False', '            return {"ok": False')], O),
    ("a reopening that fails is tried for ever", U, [("        src = open_camera(None, fps)\n", "        try:\n            src = open_camera(None, fps)\n        except Exception:\n            continue\n")], O),
    ("a failed exposure hands the camera over", U, [("            src.info[\"uvc\"] = apply(", "            src.info[\"uvc\"] = {} if reopened else apply(")], O),
    ("the profile is switched with no lock", I, [("        with self.profile_lock:\n            return self._set_profile(name)", "        if True:\n            return self._set_profile(name)")], O),
    ("the status waits for the opening", I, [("        try:\n            src = self.open_src(name)\n", "        try:\n            with self.lock:\n                src = self.open_src(name)\n")], O),
    ("the count of subscribers has no lock while the camera opens", Q, [("            with self.lock:\n                if self.subs == 0:\n                    try:\n", "            if True:\n                if self.subs == 0:\n                    try:\n")], O),
    ("a subscriber that failed is still counted", Q, [("                with self.lock:\n                    self.subs -= 1\n", "                with self.lock:\n                    self.subs -= sensor is not None\n")], N),
    ("the first of two leaving takes the camera away", Q, [('                    if self.subs == 0:\n                        try:\n                            self.camd.set_profile("board")', '                    if True:\n                        try:\n                            self.camd.set_profile("board")')], N),
    ("the tap stays", Q, [("                self.camd.untap(tap)\n", "")], N),
    ("the bunched stream is not closed before the next is opened", U, [("        src.close()\n        reopened += 1", "        reopened += 1")], O),
    ("the hub waits 3 s for the answer", R, [("SUBSCRIBE_S = 5.0", "SUBSCRIBE_S = 3.0")], T),
]
OLD = [("before: the opener", [U], T), ("before: the judge, the marks", [J, K], A), ("before: the meter", [E], B), ("before: the balance", [D], C), ("before: the tape", [P], G), ("before: the hub's player", [M], F)]
def run(tree, tests, stop=True):
    r = subprocess.run([str(root / ".venv/bin/python"), "-m", "pytest", "-q", *(["-x"] if stop else []), "-p", "no:cacheprovider", *tests], cwd=tree, capture_output=True, text=True, timeout=900)
    return r, [l for l in r.stdout.splitlines() if l.startswith("FAILED")]
def tree_of():
    tree = Path(tempfile.mkdtemp(prefix="mut-")) / "t"
    shutil.copytree(root, tree, symlinks=True, ignore=shutil.ignore_patterns("node_modules", ".git", "run-out", ".venv"))
    return tree
def one(m):
    name, path, pairs, tests = m
    tree = tree_of()
    f = tree / path; s = f.read_text()
    for old, new in pairs:
        if s.count(old) != 1: return f"BAD {s.count(old)}x  {name}"
        s = s.replace(old, new)
    f.write_text(s)
    r, hit = run(tree, tests)
    shutil.rmtree(tree.parent, ignore_errors=True)
    return f"{'SURVIVED' if r.returncode == 0 else 'KILLED' if r.returncode == 1 and hit else f'RC{r.returncode}'}  {name}  <- {hit[0][:150] if hit else r.stdout[-200:]}"
def before(o):
    name, files, tests = o
    tree = tree_of()
    for p in files: shutil.copy(root / "tools/before" / Path(p).name, tree / p)
    _, hit = run(tree, tests, stop=False)
    shutil.rmtree(tree.parent, ignore_errors=True)
    return "\n".join([f"RED {len(hit)}  {name}", *("    " + h[:170] for h in hit)])
if __name__ == "__main__":
    if sys.argv[1:] == ["check"]:
        for name, path, pairs, *_ in MUTANTS:
            for old, _new in pairs: assert (root / path).read_text().count(old) == 1, (name, (root / path).read_text().count(old))
        print("all", len(MUTANTS), "apply"); sys.exit()
    k, n = (int(a) for a in sys.argv[1:3])
    only = sys.argv[3:]  # (files: just their mutants)
    with ThreadPoolExecutor(3) as ex:
        for line in ex.map(one, [m for m in MUTANTS if not only or m[1] in only][k::n]): print(line, flush=True)
        if k == 0 and not only:
            for line in ex.map(before, OLD): print(line, flush=True)
