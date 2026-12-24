"""Faults planted in the changed lines of #1936 by the second reader: which test catches each. uv run python review-scripts/rcalm1/mutants.py [FROM:TO]
Four copies of the checkout, one fault at a time in each; the quick tests first, those on the emulator for what they let through."""

import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

ROOT = Path.cwd()
OUT = Path(os.environ.get("OUT", "/tmp"))
HEARD, RT, MODES, HOST, BRAKE, SESS, EST, BALL, FRAME = (
    "host/session/heard.py",
    "host/served/rtrun.py",
    "host/session/modes.py",
    "host/session/host.py",
    "host/session/brake.py",
    "host/served/realsession.py",
    "control/estimator.py",
    "host/served/realball.py",
    "host/session/hostframe.py",
)
QUICK = "test_heard test_plate_pose_history test_balance_heard test_require_on_settle test_balance_stamp test_modectx test_ballgate test_host test_brake_jump test_trialmeter test_ball_score test_ballplay test_sense_ball test_balance_plant test_realsensor test_balance_sensing test_host_trim test_rtclient_e2e test_playframe".split()
EMU = "test_plate_pose_emu test_stop_rests test_brake_emu test_balance_ending_emu".split()
M = [
    ("no fault", HEARD, "STREAM_OMEGA = 135.0", "STREAM_OMEGA = 135.0"),
    ("past the last tick its pose as it was", HEARD, "(_followed(asked, (ti, pose), t), ti - t)", "(pose, ti - t)"),
    ("the filter is slower than the daemon's", HEARD, "STREAM_OMEGA = 135.0", "STREAM_OMEGA = 100.0"),
    ("a first-order filter", HEARD, "1 - (1 + w) * np.exp(-w)", "1 - np.exp(-w)"),
    ("only one HISTORY of what was asked", HEARD, "forget(asked, t - HISTORY)", "forget(asked, t)"),
    ("only the newest of what was asked", HEARD, "forget(asked, t - HISTORY)", "forget(asked, t + 2 * HISTORY)"),
    ("what was asked is never forgotten", HEARD, "    forget(asked, t - HISTORY)\n", ""),
    ("the distance at the last tick never goes", HEARD, " * (1 - _gone(t - last[0]))", ""),
    ("the distance at the last tick is left out", HEARD, "return on(t) + (last[1] - on(last[0])) * (1 - _gone(t - last[0]))", "return on(t)"),
    ("the newest pose asked for is the plate's at once", HEARD, "return on(t) + (last[1] - on(last[0])) * (1 - _gone(t - last[0]))", "return poses[-1]"),
    ("the age has the wrong sign", HEARD, "(_followed(asked, (ti, pose), t), ti - t)", "(_followed(asked, (ti, pose), t), t - ti)"),
    ("in a hole the far end is the nearest", HEARD, "min(ti - t, after[0] - t, key=abs)", "max(ti - t, after[0] - t, key=abs)"),
    ("in a hole the reading counts in full", HEARD, "min(ti - t, after[0] - t, key=abs)", "0.0"),
    ("what is off at the hole's end is made up backwards", HEARD, "off * ((t - ti) / gap)", "off * ((after[0] - t) / gap)"),
    ("what is off at the hole's end is not made up", HEARD, "_followed(asked, (ti, pose), t) + off * ((t - ti) / gap)", "_followed(asked, (ti, pose), t)"),
    ("what is off at the hole's end is made up at once", HEARD, "off * ((t - ti) / gap)", "off"),
    ("a hole is crossed on the line between its ends", HEARD, "_followed(asked, (ti, pose), t) + off * ((t - ti) / gap)", "pose + (after[1] - pose) * ((t - ti) / gap)"),
    ("in a hole the pose at its start", HEARD, "_followed(asked, (ti, pose), t) + off * ((t - ti) / gap)", "pose"),
    ("what is off at the hole's end is told at its start", HEARD, "off = after[1] - _followed(asked, (ti, pose), after[0])", "off = after[1] - pose"),
    ("the last tick's setpoint stands 20 ms", HEARD, "if t - ti <= 2 * period else", "if t - ti <= 16 * period else"),
    ("a hole of 20 ms is none", HEARD, "(gap := after[0] - ti) <= 2 * period", "(gap := after[0] - ti) <= 17 * period"),
    ("what the stream before asked for is kept", RT, "                self.host.asked.clear()", "                pass"),
    ("what was asked is forgotten on every pass", RT, "            if changed:\n                self.host.asked.clear()", "            if True:\n                self.host.asked.clear()"),
    ("what was asked is not kept", RT, "                heard.ask(self.host.asked, self.clock.now(), pose_vec)", "                pass"),
    ("what was asked is kept 20 ms late", RT, "heard.ask(self.host.asked, self.clock.now(), pose_vec)", "heard.ask(self.host.asked, self.clock.now() + 0.02, pose_vec)"),
    ("what was asked is kept 20 ms early", RT, "heard.ask(self.host.asked, self.clock.now(), pose_vec)", "heard.ask(self.host.asked, self.clock.now() - 0.02, pose_vec)"),
    ("the log's row has the age in s", RT, "round(age * 1e3, 1)", "round(age, 4)"),
    ("the filter is told the last tick's", MODES, "heard.at(host.ticks, host.asked, t, 1 / host.rate)", "heard.at(host.ticks, host.asked, host.ticks[-1][0], 1 / host.rate)"),
    ("the filter is told the telemetry's", MODES, "return host.setpoint if at is None else at[0]", "return host.setpoint"),
    ("the filter is told it without what was asked", MODES, "heard.at(host.ticks, host.asked, t, 1 / host.rate)", "heard.at(host.ticks, type(host.asked)(), t, 1 / host.rate)"),
    ("a frame ahead of the filter: told the last tick's", MODES, "_told(host, f.t) - self.level", "_told(host, host.ticks[-1][0] if host.ticks else f.t) - self.level"),
    ("a pose worked out counts as a known one", MODES, "blur = 0.0 if known is None else float(", "blur = 0.0 if True else float("),
    ("the blur is a length", MODES, "[:2] - xy) ** 2).sum())", "[:2] - xy) ** 2).sum() ** 0.5)"),
    ("the blur is against the same pose", MODES, "host.belief(f.t + to + 1e-6) if to", "host.belief(f.t + 1e-6) if to"),
    ("the blur is against the pose on the other side", MODES, "host.belief(f.t + to + 1e-6) if to", "host.belief(f.t - to + 1e-6) if to"),
    ("the filter is not told of the blur", MODES, "self.est.correct(f.t, xy, blur)", "self.est.correct(f.t, xy)"),
    ("every frame counts as one no tick told", MODES, "                if to:\n", "                if True:\n"),
    ("no frame counts as one no tick told", MODES, "                if to:\n", "                if False:\n"),
    ("the age kept is signed", MODES, "host.unposed + 1, abs(to)", "host.unposed + 1, to"),
    ("a frame with no pose at all is not counted", MODES, "host.unposed, host.unposed_s = host.unposed + 1, None", "host.unposed_s = None"),
    ("a frame worked out is not taken", MODES, "        if not took:\n            return f\n", "        if not took or known is not None:\n            return f\n"),
    ("the blur is not in the gain", EST, "K = P[:, 0] / (P[0, 0] + self._noise_var() + blur)", "K = P[:, 0] / (P[0, 0] + self._noise_var())"),
    ("the blur is not in the first frame's", EST, "np.diag([s.meas_mm**2 + blur, ", "np.diag([s.meas_mm**2, "),
    ("the blur is taken off", EST, "K = P[:, 0] / (P[0, 0] + self._noise_var() + blur)", "K = P[:, 0] / (P[0, 0] + self._noise_var() - 0.5 * min(blur, 1.0))"),
    ("the pose is read without what was asked", HOST, "heard.at(self.ticks, self.asked, t - LAG - 1e-12", "heard.at(self.ticks, deque(), t - LAG - 1e-12"),
    ("the belief says no age", HOST, "self.center + pose[:3], to", "self.center + pose[:3], 0.0"),
    ("the drives' lateness counts twice", HOST, "heard.at(self.ticks, self.asked, t - LAG - 1e-12", "heard.at(self.ticks, self.asked, t - 2 * LAG - 1e-12"),
    ("sense does not say the pose's age", BALL, 'if to else {}', 'if False else {}'),
    ("sense says an age off the drives too", BALL, "return None if at is None else (*at, 0.0)", "return None if at is None else (*at, 0.01)"),
    ("sense says the age off the plate not", BALL, "return _off_plate(session, sensor, reply, at) | aged", "return _off_plate(session, sensor, reply, at)"),
    ("the state says no count", FRAME, '"unposed": h.unposed', '"unposed": 0'),
    ("a hold stands when the ticks inside the 40 ms do", SESS, "known[before - 1 :]", "known[before:]"),
    ("the link time never counts as back", RT, "            self._timed = math.isfinite(ts)\n", "            self._timed = self._timed and math.isfinite(ts)\n"),
    ("the telemetry's tick at the time it came", RT, "[(ts, snap.pose)]", "[(now, snap.pose)]"),
]


def one(copies: Queue, m: tuple[str, str, str, str]) -> str:
    name, file, old, new = m
    c: Path = copies.get()
    t0, src = time.monotonic(), (ROOT / file).read_text()
    try:
        if src.count(old) != 1:
            return f"NOT PLANTED  {name}: {src.count(old)} places"
        (c / file).write_text(src.replace(old, new))
        for tier, files, limit in (("quick", QUICK, 600), ("emulator", EMU, 900)):
            fs = [f"tests/{f}.py" for f in files]
            env = {**os.environ, "PYTHONPATH": str(c), "PYTHONDONTWRITEBYTECODE": "1"}
            cmd = [str(ROOT / ".venv/bin/python"), "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "-m", "not timing", *fs]
            try:
                r = subprocess.run(cmd, cwd=c, env=env, capture_output=True, text=True, timeout=limit)
                out, rc = r.stdout + r.stderr, r.returncode
            except subprocess.TimeoutExpired as e:
                out, rc = str(e.stdout)[-3000:], 99
            (OUT / f"{M.index(m):02d}-{tier}.txt").write_text(out)
            if rc:
                why = [x for x in out.splitlines() if x.startswith(("FAILED", "ERROR"))]
                return f"CAUGHT  {name} | {tier} rc {rc} {why[0][:200] if why else out[-200:]!r} | {time.monotonic() - t0:.0f} s"
        return f"SURVIVED  {name} | {time.monotonic() - t0:.0f} s"
    finally:
        (c / file).write_text(src)
        copies.put(c)


def main() -> None:
    want = sys.argv[1:]
    copies: Queue = Queue()
    for i in range(4):
        c = Path(f"/tmp/rcalm-copy-{i}")
        shutil.rmtree(c, ignore_errors=True)
        subprocess.run(["cp", "-a", str(ROOT), str(c)], check=True)
        copies.put(c)
    with ThreadPoolExecutor(4) as pool:
        part = slice(*map(int, want[0].split(":"))) if want else slice(None)
        for line in pool.map(lambda m: one(copies, m), M[part]):
            print(line, flush=True)


if __name__ == "__main__":
    main()
