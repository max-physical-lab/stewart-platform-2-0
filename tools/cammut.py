"""Each mutant of the change on its own, against the tests that are to see it; then the new tests on the code before it. A line each: KILLED or SURVIVED."""
import shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
root = Path(__file__).resolve().parents[1]
S, R, H, L = "host/served/realsensor.py", "vision/remote.py", "host/served/realhold.py", "host/served/realball.py"
C, N = "tests/test_camera_hold.py", "tests/test_sense_ball.py"
LOST = "    if live.trials.trial is None or camera is None or camera.fault is None or not isinstance(s.host.mode, Hold):"
MUTANTS = [
    ("(none: this line must say SURVIVED)", S, [], [C, N, "tests/test_realsensor.py"]),
    ("a look that is over keeps a broken stream", S, [("    sensor.unlinger()\n", "")], [C, N]),
    ("a row at each pass", S, [("(drives or why != sensor.told)", "True")], [C]),
    ("a row only for a mode that drives", S, [("(drives or why != sensor.told)", "drives")], [C]),
    ("a mode stopped on a loss already told is no row", S, [("(drives or why != sensor.told)", "why != sensor.told")], [C]),
    ("what was told is never forgotten", S, [("        if frames:\n            sensor.told = None\n", "")], [C]),
    ("what was told is forgotten with no frame", S, [("        if frames:\n            sensor.told = None\n", "        sensor.told = None\n")], [N]),
    ("what was told is not kept", S, [("    sensor.told = why\n", "")], [C]),
    ("any mode is stopped, not only one on the frames", S, [("runner.host.mode is not None and runner.host.mode.frame is not None:", "runner.host.mode is not None:")], [C]),
    ("the mode goes on when the camera is lost", S, [("        runner.host.mode = stop_mode(runner.host)\n", "        pass\n")], [C]),
    ("the loss is not in the log", S, [('        runner.log.add("camera_fault", why=why)', "        pass")], [C]),
    ("a look does not say the camera's reason", L, [("sensor.told or f", "f")], [N]),
    ("the last one lets go in two steps", R, [("            sock = None if self.wants else self._leave()\n        _close(sock)", "            last = not self.wants\n        if last:\n            with self.lock:\n                sock = self._leave()\n            _close(sock)")], [C]),
    ("a failed open is told in two steps", R, [('                self.opening, self.open_error = False, f"{type(e).__name__}: {e}"', '                self.open_error = f"{type(e).__name__}: {e}"\n            with self.lock:\n                self.opening = False')], [C]),
    ("an answer that cannot be read is not caught", R, [("        except Exception as e:  # noqa: BLE001 the holder's to read", "        except (OSError, RuntimeError, ValueError) as e:  # noqa: BLE001 the holder's to read")], [C]),
    ("the answer is read once the connection is in", R, [('            info = ok["info"]\n', ""), ("sock, rd, info, False", 'sock, rd, ok["info"], False')], [C]),
    ("the reader is left blocked", R, [("        sock.shutdown(socket.SHUT_RDWR)  # (its reader may be blocked in a read)", "        pass")], [C]),
    ("a trial whose time was up is told as done", H, [("    if live.trials.trial is None or camera is None", "    if live.trials.trial is None or live.trials.trial.over(s.host.t) or camera is None")], [C]),
    ("a lost camera with no trial ends something", H, [("live.trials.trial is None or camera is None", "camera is None")], [C]),
    ("a trial without a camera breaks the watchdog", H, [(" or camera is None or camera.fault is None", " or camera.fault is None")], [C]),
    ("a trial held for something else ends for its camera", H, [(" or camera is None or camera.fault is None", " or camera is None")], [C]),
    ("the watchdog is before the tick", H, [(" or camera.fault is None or not isinstance(s.host.mode, Hold):", " or camera.fault is None:")], [C]),
]
OLD = [("before: the subscription", [R], [C]), ("before: the trial's end", [H], [C]), ("before: the tick's camera pass and the look", [S, L], [C, N])]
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
