"""Each mutant of the change on its own, against the tests that are to see it; then the new tests on the code before it. A line each: KILLED or SURVIVED."""
import shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
root = Path(__file__).resolve().parents[1]
S, R, M, Q = "host/served/realsensor.py", "vision/remote.py", "host/served/realmodes.py", "core/threadqos.py"
C, B, T = ["tests/test_camera_hold.py"], ["tests/test_balance_start.py"], ["tests/test_threadqos_role.py"]
MUTANTS = [
    ("(none: this line must say SURVIVED)", S, [], [*C, *B, *T]),
    ("the reader is left blocked", R, [("        sock.shutdown(socket.SHUT_RDWR)  # (its reader may be blocked in a read)", "        pass")], C),
    ("a broken camera with no frame yet is opening", S, [("        if self.fault is not None:\n            return \"dead\"\n", "        if self.fault is not None and self.held.flowing:\n            return \"dead\"\n")], C),
    ("the next connection gets the last one's frames", R, [("        self.queue.clear()\n        self.anchor, self.last_t", "        self.anchor, self.last_t")], C),
    ("the next connection knows the last one's spots", S, [("            self.still = None  # a new", "            pass  # a new")], C),
    ("the mode is stopped only when no second run waits", S, [("if drives := runner.host.mode is not None", "if drives := sensor.runs < 2 and runner.host.mode is not None")], C),
    ("a closed session keeps the look", S, [("        self.unlinger()\n        self.sensor.stop()", "        self.sensor.stop()")], C),
    ("a closed session keeps the subscription", S, [("        self.unlinger()\n        self.sensor.stop()", "        self.unlinger()")], C),
    ("a break before a frame is a row at each try", S, [("        if frames:\n            sensor.told = None\n", "        sensor.told = None\n")], C),
    ("a failed start lets the running trial's camera go", M, [("hold is not None and live.trials.camera is not hold", "hold is not None")], B),
    ("the throttled role", Q, [("TASK_DEFAULT_APPLICATION = 1, 7", "TASK_DEFAULT_APPLICATION = 1, 5")], T),
    ("the foreground role", Q, [("TASK_DEFAULT_APPLICATION = 1, 7", "TASK_DEFAULT_APPLICATION = 1, 1")], T),
    ("a priority that cannot be read is fine", Q, [("(got := priority()) is None or got < PRIORITY", "(got := priority()) is not None and got < PRIORITY")], T),
    ("the warning needs a refused call", Q, [("    if (got := priority()) is None or got < PRIORITY:", "    got = priority()\n    if rc:")], T),
    ("the class above the hub", Q, [("USER_INITIATED = 0x19", "USER_INITIATED = 0x21")], T),
]
OLD = []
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
    with ThreadPoolExecutor(3) as ex:
        for line in ex.map(one, MUTANTS[k::n]): print(line, flush=True)
        if k == 0:
            for line in ex.map(before, OLD): print(line, flush=True)
