"""Planted faults of the plate's pose history (#1936): python review-scripts/calm/mutants.py. Each is written into a clean checkout, the tests named are run, and the
file is put back; every one should be caught (a test red)."""
import subprocess
import sys
from pathlib import Path

HEARD, HOST, MODES, RUN, BRAKE, SESS, FRAME, BALL = (f"host/{x}.py" for x in ("session/heard", "session/host", "session/modes", "served/rtrun", "session/brake", "served/realsession", "session/hostframe", "served/realball"))
KF = "control/estimator.py"
T = ["tests/test_heard.py", "tests/test_plate_pose_history.py", "tests/test_balance_heard.py"]
REST = ["tests/test_require_on_settle.py"]
EST = ["tests/test_balance_sensing.py"]
FAULTS = [
    ("the last tick's setpoint stands for ever, told by a tick", HEARD, '(_followed(asked, (ti, pose), t), ti - t)', '(pose, 0.0)', T),
    ("the last tick's setpoint stands, its age said", HEARD, '(_followed(asked, (ti, pose), t), ti - t)', '(pose, ti - t)', T),
    ('worked out past the last tick, but told by a tick', HEARD, '(_followed(asked, (ti, pose), t), ti - t)', '(_followed(asked, (ti, pose), t), 0.0)', T),
    ('a hole is the setpoint before it', HEARD, 'return _followed(asked, (ti, pose), t) + off * ((t - ti) / gap), min', 'return pose, min', T),
    ('a hole is the line between its ends', HEARD, 'return _followed(asked, (ti, pose), t) + off * ((t - ti) / gap), min', 'return pose + (after[1] - pose) * ((t - ti) / gap), min', T),
    ('a hole does not meet the tick at its end', HEARD, ' + off * ((t - ti) / gap), min', ', min', T),
    ('a hole is off all the way by what it is off by at its end', HEARD, 'off * ((t - ti) / gap)', 'off', T),
    ('a hole is told by a tick', HEARD, 'min(ti - t, after[0] - t, key=abs)', '0.0', T),
    ('a hole says the farther end', HEARD, 'min(ti - t, after[0] - t, key=abs)', 'max(ti - t, after[0] - t, key=abs)', T),
    ("before the first tick the first one's setpoint", HEARD, '        after = (ti, pose)\n    return None', '        after = (ti, pose)\n    return None if after is None else (after[1], 0.0)', T),
    ('the setpoint is where it is asked to be at once', HEARD, '    return 1 - (1 + w) * np.exp(-w)', '    return 1.0 * (w > 0)', T),
    ('a filter of the first order', HEARD, '    return 1 - (1 + w) * np.exp(-w)', '    return 1 - np.exp(-w)', T),
    ("another filter than the daemon's", HEARD, 'STREAM_OMEGA = 135.0', 'STREAM_OMEGA = 120.0', T),
    ('what is asked for later than t counts', HEARD, 'np.maximum(s, 0.0)', 'np.abs(s)', T),
    ('where the last tick was does not count', HEARD, '    return on(t) + (last[1] - on(last[0])) * (1 - _gone(t - last[0]))', '    return on(t)', T),
    ("the last tick's distance from what was asked stays", HEARD, ' * (1 - _gone(t - last[0]))', '', T),
    ('all that was ever asked is kept', HEARD, '    forget(asked, t - HISTORY)\n', '', T),
    ('only the last HISTORY of what was asked is kept', HEARD, '    forget(asked, t - HISTORY)\n', '    forget(asked, t)\n', T),
    ('what was asked is not kept', RUN, 'heard.ask(self.host.asked, self.clock.now(), pose_vec)', 'pass', T),
    ('a pose a stop held back is kept as asked', RUN, '        elif pose_vec is not None and not self._freeze_latch:\n', '        elif pose_vec is not None and self._freeze_latch:\n            heard.ask(self.host.asked, self.clock.now(), pose_vec)\n        elif pose_vec is not None:\n', T),
    ('what the last stream asked is kept for the next', RUN, '                self.host.asked.clear()', '                pass', T),
    ('what a stream asked is kept once it is over', RUN, '            if changed:\n', '            if new_stream:\n', T),
    ("what was asked is kept without the lock the ball's read goes through it under", RUN, '            with self.lock:\n                heard.ask(', '            if True:\n                heard.ask(', T),
    ("the filter's input is the telemetry's setpoint", MODES, '    return host.setpoint if at is None else at[0]', '    return host.setpoint', T),
    ("the filter's input is the newest tick's, however old", MODES, '    return host.setpoint if at is None else at[0]', '    return host.ticks[-1][1] if host.ticks else host.setpoint', T),
    ('the filter is not told how far off a reading may be', MODES, 'self.est.correct(f.t, xy, blur)', 'self.est.correct(f.t, xy)', T),
    ("the nearest tick's pose is asked for a hair before it", MODES, 'host.belief(f.t + to + 1e-6)', 'host.belief(f.t + to - 1e-6)', T),
    ('the reading is compared with itself', MODES, 'self.cam.backproject(f.px, *known[:2], radius)', 'self.cam.backproject(f.px, R, x, radius)', T),
    ('the gain does not know of the blur', KF, 'self._noise_var() + blur)', 'self._noise_var())', EST),
    ("a new ball's place does not know of the blur", KF, 's.meas_mm**2 + blur, s.v0**2', 's.meas_mm**2, s.v0**2', EST),
    ('frames read on a worked-out pose are not counted', MODES, 'host.unposed, host.unposed_s = host.unposed + 1, abs(to)', 'pass', T),
    ('frames of no known pose are not counted', MODES, 'host.unposed, host.unposed_s = host.unposed + 1, None', 'pass', T),
    ('the age said is the one before', MODES, 'host.unposed, host.unposed_s = host.unposed + 1, None', 'host.unposed += 1', T),
    ('no log row', RUN, 'self._rises.say(self.log, "frames_unposed", self.host.unposed, self.clock.now(), **row)', 'pass', T),
    ('the log row does not say the age', RUN, 'self.host.unposed, self.clock.now(), **row)', 'self.host.unposed, self.clock.now())', T),
    ('the status does not count them', FRAME, '"unposed": h.unposed,', '"unposed": 0,', ["tests/test_host_trim.py"]),
    ('a read of the ball does not say its pose was worked out', BALL, 'if to else {}', 'if False else {}', ["tests/test_sense_ball.py"]),
    ('a read of the ball takes a pose that is not known', BALL, '    if (known := _plate(session, f.t)) is None:', '    if (known := _plate(session, f.t)) is False:', ["tests/test_sense_ball.py"]),
    ("a read of the ball always says a pose's age", BALL, 'if to else {}', '', ["tests/test_sense_ball.py"]),
    ("late ticks go to the end", HEARD, "        while i and ticks[i - 1][0] > t:\n            i -= 1\n", "", T),
    ("a tick heard of twice is kept twice", HEARD, "            continue\n", "            pass\n", T),
    ("nothing is forgotten", HEARD, "    if ticks:\n        forget(ticks, ticks[-1][0])\n", "", T),
    ("the drives' lateness is left out", HOST, "t - LAG - 1e-12", "t - 1e-12", T),
    ("the tape is not heard", RUN, "        self._mirror_tape()\n\n", "\n", T),
    ("the telemetry's tick is not kept", RUN, "                heard.hear(self.host.ticks, [(ts, snap.pose)], 1 / self.rate)\n            z, trim", "                pass\n            z, trim", T),
    ("a tape from before the link time was lost is kept", RUN, "if new and self._timed:", "if new:", T),
    ("a lost link time leaves the history", RUN, "                self.host.ticks.clear()\n", "                pass\n", T),
    ("a stop's speed is from the telemetry's crank angles", BRAKE, "(np.asarray(x, float), host.q) for x in (x0, x1))", "(np.asarray(x, float), host.q) for x in (x0, x1))\n    q1 = np.asarray(host.q, float)", T),
    ("a hold stands after two ticks", SESS, "sum(t <= known[-1][0] - STOOD_S + 1e-9 for t, _ in known)", "len(known) - 1", REST),
    ("the setpoint in force as the 40 ms began is not compared", SESS, "known[before - 1 :]", "known[before:]", REST),
    ("only the ends of the 40 ms are compared", SESS, "for _, p in known[before - 1 :]]", "for _, p in (known[before - 1], known[-1])]", REST),
    ("only the one in force as the 40 ms began is compared", SESS, "known[before - 1 :]", "known[before - 1 : before]", REST),
    ("the ticks before the hold count", SESS, "if t > max(since, now - HISTORY)]", "if t > now - HISTORY]", REST),
    ("a setpoint seen before the ticks stopped stands", SESS, "if t > max(since, now - HISTORY)]", "if t > since]", REST),
]


def main() -> int:
    files = sorted({t for *_, tests in FAULTS for t in tests})
    r = subprocess.run(["uv", "run", "pytest", "-q", "--no-header", "-p", "no:cacheprovider", *files], capture_output=True, text=True)
    print("control, no fault:", r.stdout.strip().splitlines()[-1], flush=True)
    if r.returncode:  # (a test that is red anyway would catch everything)
        return 1
    left = 0
    for name, file, old, new, tests in FAULTS:
        p = Path(file)
        was = p.read_text()
        assert was.count(old) == 1, (name, was.count(old))
        text = was.replace(old, new)
        if "pose_rotation(" in new and "import pose_rotation" not in text:
            text = text.replace("from kin.tilt import TiltCone\n", "from kin.crank import pose_rotation\nfrom kin.tilt import TiltCone\n")
        p.write_text(text)
        try:
            r = subprocess.run(["uv", "run", "pytest", "-q", "-x", "--no-header", "-p", "no:cacheprovider", *tests], capture_output=True, text=True)
        finally:
            p.write_text(was)
        red = [x for x in r.stdout.splitlines() if x.startswith(("FAILED", "ERROR"))]
        left += r.returncode == 0
        print("CAUGHT " if r.returncode else "MISSED ", name, "|", red[0][:140] if red else r.stdout.strip()[-140:], flush=True)
    print(f"{len(FAULTS) - left} of {len(FAULTS)} caught")
    return int(left > 0)


sys.exit(main())
