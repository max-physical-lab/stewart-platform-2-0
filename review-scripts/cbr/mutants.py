"""Mutants of the rule and the judge of camera-beat, c0172b0c7. From the root of a clean throwaway checkout:
    python review-scripts/cbr/mutants.py quick K/N [ID ...]     (--check: only that every text is there once)
Every task first runs its tests unchanged; a mutant is judged by a process of its own over the same tests. Prints one line per mutant."""

import os
import subprocess
import sys
import time
from pathlib import Path

UVC, JUDGE, MARKS, METER = "vision/uvc.py", "host/base/balljudge.py", "host/base/ballmarks.py", "host/safety/trialmeter.py"
MODES, REAL, RUN, SECS, CPU = "host/session/modes.py", "host/served/realmodes.py", "bench/ballrun.py", "vision/camd_seconds.py", "core/cpuuse.py"
LOOK = ["tests/test_uvc.py"]
J = ["tests/test_balljudge.py", "tests/test_trialmeter.py"]
T = [*J, "tests/test_ballrun.py", "tests/test_trial_finish.py", "tests/test_ball_score.py", "tests/test_ballplay.py"]
C = ["tests/test_camd_uds.py", "tests/test_cpuuse.py"]
M = [  # (id, [(file, text, what it becomes)], tests)
    ("look-one-hole", [(UVC, "return holes >= 2", "return holes >= 1")], LOOK),
    ("look-three-holes", [(UVC, "return holes >= 2", "return holes >= 3")], LOOK),
    ("look-half-as-long", [(UVC, "LOOK_S = 0.2 ", "LOOK_S = 0.1 ")], LOOK),
    ("look-twice-as-long", [(UVC, "LOOK_S = 0.2 ", "LOOK_S = 0.4 ")], LOOK),
    ("look-hole-2", [(UVC, "HOLE = 3.0 ", "HOLE = 2.0 ")], LOOK),
    ("look-hole-1", [(UVC, "HOLE = 3.0 ", "HOLE = 1.0 ")], LOOK),
    ("look-hole-5", [(UVC, "HOLE = 3.0 ", "HOLE = 5.0 ")], LOOK),
    ("look-hole-6", [(UVC, "HOLE = 3.0 ", "HOLE = 6.0 ")], LOOK),
    ("look-gaps-from-first", [(UVC, "        last = t\n", "")], LOOK),
    ("look-never", [(UVC, "if not in_bunches(src, fps):", "if True:")], LOOK),
    ("look-inverted", [(UVC, "if not in_bunches(src, fps):", "if in_bunches(src, fps):")], LOOK),
    ("look-decodes", [(UVC, "        t = src.read(lambda: False).t_recv", "        t = src.read(lambda: True).t_recv")], LOOK),
    ("look-every-rate", [(UVC, "FAST_FPS = 100.0", "FAST_FPS = 1.0")], LOOK),
    ("look-no-rate", [(UVC, "FAST_FPS = 100.0", "FAST_FPS = 200.0")], LOOK),
    ("look-only-above-120", [(UVC, "FAST_FPS = 100.0", "FAST_FPS = 120.0")], LOOK),
    ("open-not-closed", [(UVC, "        src.close()\n        reopened += 1", "        reopened += 1")], LOOK),
    ("open-once-more", [(UVC, "REOPENS = 3 ", "REOPENS = 1 ")], LOOK),
    ("open-six-times", [(UVC, "REOPENS = 3 ", "REOPENS = 6 ")], LOOK),
    ("open-says-nothing-at-the-end", [(UVC, 'event(_LOG, logging.WARNING, "camera_bunched"', 'event(_LOG, logging.INFO, "camera_bunched"')], LOOK),
    ("open-not-counted", [(UVC, 'src.info["reopened"] = reopened', 'src.info["reopened"] = 0')], LOOK),
    ("open-looks-before-exposure", [(UVC, "        if exposure_ms is not None or gain is not None:\n            src.info", "        in_bunches(src, fps) if fps >= FAST_FPS else None\n        if exposure_ms is not None or gain is not None:\n            src.info")], LOOK),
    # the judge
    ("thin-never", [(JUDGE, 'if None in thin else {"void": thin[0]}', 'if None in thin else {"fail": fails[0]}')], J),
    ("thin-always", [(JUDGE, "    if due[k] - got[k] <= tracking.BALL_GAP_S * fps:\n        return None\n", "")], J),
    ("thin-half-the-gap", [(JUDGE, "<= tracking.BALL_GAP_S * fps:", "<= 0.5 * tracking.BALL_GAP_S * fps:")], J),
    ("thin-gap-and-a-half", [(JUDGE, "<= tracking.BALL_GAP_S * fps:", "<= 1.5 * tracking.BALL_GAP_S * fps:")], J),
    ("thin-gap-of-120", [(JUDGE, "<= tracking.BALL_GAP_S * fps:", "<= 12.0:")], J),
    ("thin-from-below-0", [(JUDGE, "camera[1], max(since, 0.0)", "camera[1], since")], J),
    ("thin-second-window", [(JUDGE, "starts = np.maximum(ends - BEFORE_S, since)", "starts = np.maximum(ends - 2 * BEFORE_S, since)")], J),
    ("thin-quarter-window", [(JUDGE, "starts = np.maximum(ends - BEFORE_S, since)", "starts = np.maximum(ends - BEFORE_S / 2, since)")], J),
    ("thin-window-past-since", [(JUDGE, "starts = np.maximum(ends - BEFORE_S, since)", "starts = ends - BEFORE_S")], J),
    ("thin-not-at-the-end", [(JUDGE, "ends = np.append(t[(t > since) & (t < by)], by)", "ends = np.append(t[(t > since) & (t < by)], since + 1e-3)")], J),
    ("thin-the-end-only", [(JUDGE, "ends = np.append(t[(t > since) & (t < by)], by)", "ends = np.array([by])")], J),
    ("thin-after-it-too", [(JUDGE, "ends = np.append(t[(t > since) & (t < by)], by)", "ends = np.append(t[(t > since) & (t < by + 1)], by)")], J),
    ("thin-unsorted", [(JUDGE, "np.sort(np.asarray(camera[0], float))", "np.asarray(camera[0], float)")], J),
    ("thin-first-window", [(JUDGE, "k = int((due - got).argmax())", "k = 0")], J),
    ("thin-not-for-the-rail", [(JUDGE, 'out |= _failed(p, [_contact(p, t, xy, rail["first_s"], plate, cap_deg)], camera)', 'out |= _failed(p, [_contact(p, t, xy, rail["first_s"], plate, cap_deg)], None)')], J),
    ("thin-not-for-the-marks", [(JUDGE, "out |= _failed(p, missed, camera)", "out |= _failed(p, missed, None)")], J),
    ("thin-before-the-rail", [(JUDGE, "    if share < SEEN_MIN:", '    if (thin := _thin(camera, 0.0, secs)) is not None:\n        out["void"] = thin\n    elif share < SEEN_MIN:')], J),
    ("stretch-rail-3s", [(MARKS, "return at - BACK_S, at", "return at - 2 * BACK_S, at")], J),
    ("stretch-rail-half", [(MARKS, "return at - BACK_S, at", "return at - 0.5 * BACK_S, at")], J),
    ("stretch-off-to-the-end", [(MARKS, 'if f["why"] in ("rail", "off"):', 'if f["why"] == "rail":')], J),
    ("stretch-order-only", [(MARKS, "return at, min((t for t in orders if t > at), default=p.secs)", "return at, at + BACK_S")], J),
    ("stretch-to-the-end", [(MARKS, "return at, min((t for t in orders if t > at), default=p.secs)", "return at, p.secs")], J),
    ("stretch-from-the-start", [(MARKS, "return at, min((t for t in orders if t > at), default=p.secs)", "return 0.0, min((t for t in orders if t > at), default=p.secs)")], J),
    ("stretch-kick-at", [(MARKS, "orders = [m[0] for m in p.targets] if p.path is None else [k.at - k.over for k in p.path.kicks]", "orders = [m[0] for m in p.targets] if p.path is None else [k.at + k.over for k in p.path.kicks]")], J),
    ("stretch-no-kicks", [(MARKS, "orders = [m[0] for m in p.targets] if p.path is None else [k.at - k.over for k in p.path.kicks]", "orders = [m[0] for m in p.targets]")], J),
    ("loop-first-mark-only", [(JUDGE, "out |= _failed(p, missed, camera)", "out |= _failed(p, missed[:1], camera)")], J),
    ("loop-last-mark", [(JUDGE, '{"fail": fails[thin.index(None)]}', '{"fail": fails[-1]}')], J),
    ("loop-names-the-first", [(JUDGE, '{"fail": fails[thin.index(None)]}', '{"fail": fails[0]}')], J),
    ("loop-any-thin-is-void", [(JUDGE, 'if None in thin else {"void": thin[0]}', 'if not any(thin) else {"void": next(x for x in thin if x)}')], J),
    ("loop-says-the-last-reason", [(JUDGE, '{"void": thin[0]}', '{"void": thin[-1]}')], J),
    ("loop-keeps-ok", [(JUDGE, 'if k != "ok"} for m in asked.marks', 'if k != "k"} for m in asked.marks')], J),
    # what the meter is told
    ("meter-only-with-a-ball", [(METER, "        self.frames.append(when)\n        if not ball:\n            return\n", "        if not ball:\n            return\n        self.frames.append(when)\n")], T),
    ("meter-only-taken", [(METER, "        self.frames.append(when)\n", ""), (METER, "        x, y = np.asarray(xy, float)\n", "        self.frames.append(when)\n        x, y = np.asarray(xy, float)\n")], T),
    ("meter-blind-is-unread", [(METER, "        if not ball:\n            return\n", "")], T),
    ("meter-no-camera", [(METER, "camera=None if self.fps is None else (self.frames, self.fps),", "camera=None,")], T),
    ("meter-120", [(METER, "else (self.frames, self.fps),", "else (self.frames, 120.0),")], T),
    ("start-without-rate", [(REAL, "Meter(begun, meter.home, meter.cap_deg, fps)", "Meter(begun, meter.home, meter.cap_deg)")], T),
    ("start-keeps-old-sight", [(REAL, "        mode.on_sight = fresh.see\n", "")], T),
    ("mode-says-seen-frames-only", [(MODES, "        if self.on_sight is not None:\n            self.on_sight(f.t, f.xy", "        if self.on_sight is not None and f.px is not None:\n            self.on_sight(f.t, f.xy")], T),
    ("mode-unposed-is-a-ball", [(MODES, "self._goal(f.t), read)", "self._goal(f.t), f.px is not None)")], T),
    ("mode-always-read", [(MODES, "self._goal(f.t), read)", "self._goal(f.t), True)")], T),
    ("tape-frames-with-a-ball", [(RUN, "camera=(since, fps),", "camera=(since[had], fps),")], T),
    ("tape-no-camera", [(RUN, "camera=(since, fps),", "camera=None,")], T),
    ("tape-start-first-frame", [(RUN, "else t[had][0] if had.any() else 0.0)", "else t[0] if len(t) else 0.0)")], T),
    # the line a second
    ("second-counts-all", [(SECS, "        new = count - before\n", "        new = count\n")], C),
    ("second-longest-is-mean", [(SECS, "round(max(gaps) * 1e3, 1)", "round(sum(gaps) / len(gaps) * 1e3, 1)")], C),
    ("second-never-stops", [(SECS, "while not sensor.stop_flag.wait(EVERY_S):", "while not sensor.stop_flag.wait(EVERY_S) or True:")], C),
]
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "SP2_NO_JOBDESK": "a reviewer's throwaway checkout"}


def run(files: list[str]) -> tuple[int, str]:
    """The files by the repo's own runners, all tiers but timing -> (exit code, its last lines)."""
    if files[0].endswith(".mjs"):
        cmd = ["sh", "tools/node-test.sh", *files]
    else:
        cmd = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "-m", "not timing", *files]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=150, env=ENV)
    except subprocess.TimeoutExpired:
        return 1, "over 150 s"
    said = [x for x in (r.stdout + r.stderr).splitlines() if x.startswith(("FAILED", "ERROR", "E  ", "not ok")) or " passed" in x or " failed" in x]
    return r.returncode, " | ".join(x.strip()[:220] for x in said[-3:])


def main() -> int:
    kind, part, *ids = [a for a in sys.argv[1:] if a != "--check"]
    k, n = (int(x) for x in part.split("/"))
    all_ = [(i, e, t) for i, e, t in M if (not ids or i in ids)]
    todo = all_[k::n]
    for i, edits, tests in todo:
        for f, a, _ in edits:
            assert Path(f).read_text().count(a) == 1, (i, f, a, Path(f).read_text().count(a))
        tests[:] = [t for t in tests if Path(t).exists() or print("no such test file", t)]
    if "--check" in sys.argv:
        print(len(todo), "mutants, every text there once")
        return 0
    green = {}
    for tests in {tuple(t): t for _, _, t in todo}.values():
        t0 = time.monotonic()
        green[tuple(tests)] = (r := run(tests))[0] == 0
        print("UNCHANGED rc", r[0], f"{time.monotonic() - t0:.0f} s", " ".join(tests), "--", r[1], flush=True)
    alive, dead, unjudged = [], [], []
    for i, edits, tests in todo:
        if not green[tuple(tests)]:
            unjudged.append(i)
            continue
        old = {f: Path(f).read_text() for f, _, _ in edits}
        for f, a, b in edits:
            Path(f).write_text(Path(f).read_text().replace(a, b))
        try:
            rc, said = run(tests)
        finally:
            for f, text in old.items():
                Path(f).write_text(text)
        (alive if rc == 0 else dead if rc == 1 else unjudged).append(i)
        print("SURVIVED" if rc == 0 else "killed" if rc == 1 else f"BROKEN rc {rc}", i, "--", said, flush=True)
    print(f"{kind} {part}: {len(dead)} of {len(todo)} killed; survived {alive}; not judged {unjudged}")
    return 1 if unjudged else 0


if __name__ == "__main__":
    sys.exit(main())
