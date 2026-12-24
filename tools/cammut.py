"""Each mutant of the change on its own, against the tests that are to see it; then the new tests on the code before it. A line each: KILLED or SURVIVED."""
import shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
root = Path(__file__).resolve().parents[1]
U, T = "vision/uvc.py", ["tests/test_uvc.py"]
J, K, E, D, P, M = "host/base/balljudge.py", "host/base/ballmarks.py", "host/safety/trialmeter.py", "host/session/modes.py", "bench/ballrun.py", "host/served/realmodes.py"
A, B, C, F, G = ["tests/test_balljudge.py"], ["tests/test_trialmeter.py"], ["tests/test_ball_score.py"], ["tests/test_trial_finish.py"], ["tests/test_ballrun.py"]
S, N, V, W = "vision/camd_seconds.py", ["tests/test_camd_uds.py"], "vision/sensor.py", ["tests/test_vision_sensor.py"]
MUTANTS = [
    ("(none: this line must say SURVIVED)", U, [], [*T, *A, *B, *C, *F, *G]),
    ("too few frames are nobody's", J, [('return {"fail": fails[thin.index(None)]} if None in thin else {"void": thin[0]}', 'return {"fail": fails[0]}')], A),
    ("the failure is kept beside the void", J, [('return {"fail": fails[thin.index(None)]} if None in thin else {"void": thin[0]}', 'return {"fail": fails[thin.index(None)]} if None in thin else {"void": thin[0], "fail": fails[0]}')], A),
    ("a passed run is asked too", J, [('    out["ok"] = out["void"] is None and "fail" not in out\n', '    out["void"] = out["void"] or ("fail" not in out and _thin(camera, 0.0, p.secs)) or None\n    out["ok"] = out["void"] is None and "fail" not in out\n')], A),
    ("half as many missing are too many", J, [("<= tracking.BALL_GAP_S * fps", "<= 0.5 * tracking.BALL_GAP_S * fps")], A),
    ("twice as many missing are none", J, [("<= tracking.BALL_GAP_S * fps", "<= 2 * tracking.BALL_GAP_S * fps")], A),
    ("counted over the whole stretch", J, [("starts = np.maximum(ends - BEFORE_S, since)", "starts = np.full_like(ends, since)")], A),
    ("counted from before the stretch", J, [("starts = np.maximum(ends - BEFORE_S, since)", "starts = ends - BEFORE_S")], A),
    ("counted to the program's end", J, [("(t > since) & (t < by)], by)", "t > since], 24.0)")], A),
    ("counted from the program's start", J, [("ends = np.append(t[(t > since) & (t < by)], by)", "since = 0.0; ends = np.append(t[t < by], by)")], A),
    ("only the last half second is asked", J, [("ends = np.append(t[(t > since) & (t < by)], by)", "ends = np.array([by])")], A),
    ("a stretch before the start has frames due", J, [("camera[1], max(since, 0.0)", "camera[1], since")], [*A, *B]),
    ("the order's own stretch is not known", K, [("    orders = [m[0] for m in p.targets]", "    return at - BACK_S, at\n    orders = [m[0] for m in p.targets]")], A),
    ("a mark not kept is not asked of the camera", J, [('        out |= _failed(p, missed, camera)', '        out |= _failed(p, missed, None)')], A),
    ("only the first missed mark is asked about", J, [('        out |= _failed(p, missed, camera)', '        out |= _failed(p, missed[:1], camera)')], A),
    ("the last missed mark speaks", J, [('return {"fail": fails[thin.index(None)]} if None in thin else {"void": thin[0]}', 'return {"fail": fails[-1]} if None in thin else {"void": thin[0]}')], A),
    ("one thin stretch is enough", J, [('return {"fail": fails[thin.index(None)]} if None in thin else {"void": thin[0]}', 'return {"fail": fails[0]} if not any(thin) else {"void": next(x for x in thin if x)}')], A),
    ("the threshold is 12 frames at any rate", J, [("<= tracking.BALL_GAP_S * fps", "<= 12")], A),
    ("the meter says 120 frames a second whatever the camera", E, [("(self.frames, self.fps)", "(self.frames, 120.0)")], B),
    ("a contact is asked about to the next order", K, [("in (\"rail\", \"off\")", "in (\"off\",)")], A),
    ("the path's farthest is asked about to the next order", K, [("in (\"rail\", \"off\")", "in (\"rail\",)")], A),
    ("a push off a path lasts to the end", K, [("[k.at - k.over for k in p.path.kicks]", "[]")], A),
    ("a point lasts to the end", K, [("    orders = [m[0] for m in p.targets]", "    orders = [m[0] for m in ()]")], A),
    ("a frame without the ball is none", E, [("        self.frames.append(when)\n        if not ball:\n            return\n", "        if not ball:\n            return\n        self.frames.append(when)\n")], B),
    ("a frame the gate did not take is none", E, [("        self.frames.append(when)\n        if not ball:\n            return\n        if xy is None:\n            self.unread.append(when)\n            return\n", "        if not ball:\n            self.frames.append(when)\n            return\n        if xy is None:\n            self.unread.append(when)\n            return\n        self.frames.append(when)\n")], B),
    ("a frame without the ball is an untaken sighting", E, [("        if not ball:\n            return\n", "")], B),
    ("the meter hands no frames over", E, [("camera=None if self.fps is None else (self.frames, self.fps),", "camera=None,")], B),
    ("the meter of the program has no rate", M, [("meter.cap_deg, fps)", "meter.cap_deg)")], F),
    ("the balance tells only of frames with a ball", D, [("        if self.on_sight is not None:\n            self.on_sight(f.t", "        if self.on_sight is not None and read:\n            self.on_sight(f.t")], C),
    ("the balance says every frame had a ball", D, [("self._goal(f.t), read)", "self._goal(f.t), True)")], C),
    ("a ball seen while the plate's pose is unknown counts as read", D, [("self._goal(f.t), read)", "self._goal(f.t), f.px is not None)")], C),
    ("the last ball is told for a frame that did not take one", D, [("self.on_sight(f.t, f.xy,", "self.on_sight(f.t, self.ball[1] if self.ball is not None else None,")], C),
    ("the tape hands over the sightings only", P, [("camera=(since, fps)", "camera=(since[had], fps)")], G),
    ("the tape hands no frames over", P, [("camera=(since, fps)", "camera=None")], G),
    ("the tape's frames without a ball are sightings", P, [("np.column_stack([since, xy])[had]", "np.nan_to_num(np.column_stack([since, xy]))")], G),
    ("a hole is over one frame time", U, [("HOLE = 3.0", "HOLE = 1.0")], T),
    ("a hole is over two frame times", U, [("HOLE = 3.0", "HOLE = 2.0")], T),
    ("a hole is over six frame times", U, [("HOLE = 3.0", "HOLE = 6.0")], T),
    ("one hole is a beat", U, [("return holes >= 2", "return holes >= 1")], T),
    ("three holes are a beat", U, [("return holes >= 2", "return holes >= 3")], T),
    ("the look is half as long", U, [("LOOK_S = 0.2", "LOOK_S = 0.1")], T),
    ("the look is a second", U, [("LOOK_S = 0.2", "LOOK_S = 1.0")], T),
    ("the look decodes", U, [("        t = src.read(lambda: False).t_recv\n", "        t = src.read(lambda: True).t_recv\n")], T),
    ("the board rate is looked at too", U, [("FAST_FPS = 100.0", "FAST_FPS = 20.0")], T),
    ("no stream is looked at", U, [("FAST_FPS = 100.0", "FAST_FPS = 1000.0")], T),
    ("opened again for ever", U, [("        if reopened == REOPENS:", "        if False:")], T),
    ("once more than it says", U, [("        if reopened == REOPENS:", "        if reopened > REOPENS:")], T),
    ("more openings than a subscriber waits for", U, [("REOPENS = 2 ", "REOPENS = 3 ")], T),
    ("the old stream is not closed first", U, [("        src.close()\n", "")], T),
    ("the look is before the exposure is set", U, [("        if exposure_ms is not None or gain is not None:\n", "        fps >= FAST_FPS and in_bunches(src, fps)\n        if exposure_ms is not None or gain is not None:\n")], T),
    ("a reopening is not in the log", U, [('        event(_LOG, logging.INFO, "camera_reopened", f"{what}: closed and opened again")\n', "")], T),
    ("a beat that stays is not in the log", U, [('            event(_LOG, logging.WARNING, "camera_bunched", f"{what}: used as it is, with holes of about 45 ms")\n', "")], T),
    ("how often it was opened again is not kept", U, [('        src.info["reopened"] = reopened\n', '        src.info["reopened"] = 0\n')], T),
    ("the log goes on after the subscriber left", S, [("while not sensor.stop_flag.wait(EVERY_S):", "while not time.sleep(EVERY_S):")], N),
    ("every second tells all frames since the start", S, [("        count, said = _frames(sensor, count)", "        _, said = _frames(sensor, count)")], N),
    ("the machine is told since the start", S, [("        at, was = now, got", "        at = now")], N),
    ("the efficiency cores' time is told as the fast ones'", S, [("round(fast / busy, 2)", "round((busy - fast) / busy, 2)")], N),
    ("the clock is over all the CPU time", S, [("fast_cycles / fast / 1e9", "fast_cycles / busy / 1e9")], N),
    ("the slow cores' clock counts the fast ones' cycles", S, [("(cycles - fast_cycles) / (busy", "cycles / (busy")], N),
    ("the wait is a total, not a rate", S, [('"wait": round(wait / s, 2)', '"wait": round(wait, 2)')], N),
    ("the shortest gap is told", S, [("round(max(gaps) * 1e3, 1)", "round(min(gaps) * 1e3, 1)")], N),
    ("the last second's times are told where no frame came", S, [("[len(x) - min(new, len(x)) :]", "[-min(new, len(x)) :]")], N),
    ("the heat is told for the cores allowed", S, [('"cores_allowed": cpuuse.allowed()', '"cores_allowed": cpuuse.thermal()')], N),
    ("a frame's gap is written before the frame is counted", V, [('            if dt is not None:\n                self.period.append(dt)\n                if len(self.period) > 20 and dt > 1.5 * float(np.median(self.period)):\n                    self.n["dropped_driver"] += max(int(round(dt / float(np.median(self.period)))) - 1, 1)\n', ""), ('        dt, self.last_cap = None if self.last_cap is None else t_src - self.last_cap, t_src\n', '        dt, self.last_cap = None if self.last_cap is None else t_src - self.last_cap, t_src\n        if dt is not None:\n            self.period.append(dt)\n            if len(self.period) > 20 and dt > 1.5 * float(np.median(self.period)):\n                self.n["dropped_driver"] += max(int(round(dt / float(np.median(self.period)))) - 1, 1)\n')], W),
    ("a frame's times are written before the frame is counted", V, [('            self.ms.append(took)\n            self.cpu_ms.append(ran)\n', ""), ('        took, ran = (time.perf_counter() - t0) * 1e3, (time.thread_time() - c0) * 1e3\n', '        took, ran = (time.perf_counter() - t0) * 1e3, (time.thread_time() - c0) * 1e3\n        self.ms.append(took)\n        self.cpu_ms.append(ran)\n')], W),
    ("the detector's CPU time is its wall time since the start", V, [("(time.thread_time() - c0) * 1e3", "time.thread_time() * 1e3")], N),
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
