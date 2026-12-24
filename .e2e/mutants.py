"""Each mutant of the change on its own, against the tests that are to see it. Output: a line a mutant, KILLED or SURVIVED."""
import shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
root = Path(__file__).resolve().parents[1]
S, R, M, G, H = "host/served/realsensor.py", "vision/remote.py", "host/served/realmodes.py", "host/session/modegate.py", "host/served/realhold.py"
C, B, N = "tests/test_camera_hold.py", "tests/test_balance_start.py", "tests/test_sense_ball.py"
MUTANTS = [
    ("(none: this line must say SURVIVED)", S, "", "", [C, B, N, "tests/test_realsensor.py", "tests/test_modegate.py", "tests/test_modegate_reads.py"]),
    ("a dead stream is not let go by a look that is over", S, "            self.unlinger()  # (a look", "            pass  # (a look", [C]),
    ("the fault of a held camera is kept after its hold", S, "        return self.broke if self.held is None else self.held.error", "        self.broke = self.broke or (self.held.error if self.held is not None else None)\n        return self.broke", [C, B, N]),
    ("a held camera has no fault", S, "        return self.broke if self.held is None else self.held.error", "        return self.broke", [C, B, N]),
    ("dead is not said", S, '        if self.fault is not None:\n            return "dead"', '        if self.broke is not None:\n            return "dead"', [C]),
    ("the mode goes on when the camera is lost", S, "        runner.host.mode = stop_mode(runner.host)\n", "        pass\n", [C]),
    ("any mode is stopped, not only one on the frames", S, " and runner.host.mode is not None and runner.host.mode.frame is not None:", " and runner.host.mode is not None:", [C]),
    ("the mode is stopped only the first time", S, "    if (why := sensor.fault) is not None and", '    if not getattr(runner, "told", False) and (why := sensor.fault) is not None and not setattr(runner, "told", True) and', [C]),
    ("the loss is not in the log", S, '            runner.log.add("camera_fault", why=why)', "            pass", [C]),
    ("the wait does not look at the fault", S, "            if self.fault is not None:\n                return self.fault\n", "", [C]),
    ("the wait does not look at a refused open", S, "                return self.held.open_error", "                pass", [C, B]),
    ("the first error of an open camera is not kept", S, '                self.broke = f"{type(e).__name__}: {e}"', "                pass", ["tests/test_realsensor.py"]),
    ("a run's hold opens a new stream over its broken one", R, "            if self.sock is not None or self.opening:", "            if (self.sock is not None and self.error is None) or self.opening:", [C]),
    ("the stream opens itself again when it breaks", R, "                self.error = why\n", "                self.error, self.sock, self.opening = None, None, True\n                threading.Thread(target=self._open, daemon=True).start()\n", [C]),
    ("the last release keeps the error", R, "Anchor(), -np.inf, None\n", "Anchor(), -np.inf, self.error\n", [C]),
    ("a start does not wait for its camera", M, "        if (why := s.runner.sensor.wait_ready()) is not None:", "        if (why := None) is not None:", [B]),
    ("the readiness says no reason", G, "        camera_why=None if sensor is None else sensor.fault,\n", "", ["tests/test_modegate_reads.py"]),
    ("the refusal says no reason", G, '("" if snap.camera_why is None else f": {snap.camera_why}")', '""', ["tests/test_modegate.py", "tests/test_modegate_reads.py"]),
    ("a trial that lost its camera stands until its time is up", H, "    return dropped or late or camera_lost(live, s)\n", "    return dropped or late\n", [C]),
    ("a lost camera with no trial ends something", H, "    if tr is None or tr.over(s.host.t) or camera is None", "    if (tr is not None and tr.over(s.host.t)) or camera is None", [C]),
    ("a trial whose time was up is cut", H, "    if tr is None or tr.over(s.host.t) or camera is None", "    if tr is None or camera is None", [C]),
    ("a trial without a camera breaks the watchdog", H, " or camera is None or camera.fault is None", " or camera.fault is None", [C]),
    ("a trial held for something else ends for its camera", H, " or camera is None or camera.fault is None", " or camera is None", [C]),
    ("the watchdog is before the tick", H, " or camera.fault is None or not isinstance(s.host.mode, Hold):", " or camera.fault is None:", [C]),
]
def one(m):
    name, path, old, new, tests = m
    tree = Path(tempfile.mkdtemp(prefix="mut-")) / "t"
    shutil.copytree(root, tree, symlinks=True, ignore=shutil.ignore_patterns("node_modules", ".git", "run-out", ".venv"))
    f = tree / path; s = f.read_text()
    if old and s.count(old) != 1: return f"BAD {s.count(old)}x  {name}"
    f.write_text(s.replace(old, new) if old else s)
    r = subprocess.run([str(root / ".venv/bin/python"), "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *tests], cwd=tree, capture_output=True, text=True, timeout=900)
    shutil.rmtree(tree.parent, ignore_errors=True)
    hit = [l for l in r.stdout.splitlines() if l.startswith("FAILED")]
    return f"{'SURVIVED' if r.returncode == 0 else 'KILLED' if r.returncode == 1 and hit else f'RC{r.returncode}'}  {name}  <- {hit[0][:150] if hit else r.stdout[-200:]}"
if __name__ == "__main__":
    if len(sys.argv) > 1:
        for name, path, old, *_ in MUTANTS[1:]: assert (root / path).read_text().count(old) == 1, (name, (root / path).read_text().count(old))
        print("all", len(MUTANTS), "apply"); sys.exit()
    with ThreadPoolExecutor(3) as ex:
        for line in ex.map(one, MUTANTS): print(line, flush=True)
