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
HEARD, RT, MODES, HOST, BRAKE, SESS, RISES = (
    "host/session/heard.py",
    "host/served/rtrun.py",
    "host/session/modes.py",
    "host/session/host.py",
    "host/session/brake.py",
    "host/served/realsession.py",
    "host/rtclient/rises.py",
)
QUICK = "test_heard test_plate_pose_history test_balance_heard test_require_on_settle test_balance_stamp test_modectx test_ballgate test_host test_brake_jump test_trialmeter test_ball_score test_ballplay test_sense_ball test_balance_plant test_realsensor".split()
EMU = "test_plate_pose_emu test_stop_rests test_brake_emu test_balance_ending_emu".split()
M = [
    ("no fault", HEARD, "HOLE = 0.03", "HOLE = 0.03"),
    ("the last setpoint stands 50 ms after the ticks stop", HEARD, "if t - ti <= 2 * period else None", "if t - ti <= 40 * period else None"),
    ("a hole of 100 ms is crossed", HEARD, "HOLE = 0.03", "HOLE = 0.1"),
    ("the telemetry's 20 ms is a hole too long", HEARD, "HOLE = 0.03", "HOLE = 0.015"),
    ("the line across a hole runs backwards", HEARD, "((t - ti) / gap)", "((after[0] - t) / gap)"),
    ("every other tick is taken for the one before", HEARD, "t - ticks[i - 1][0] < period / 2", "t - ticks[i - 1][0] < 1.5 * period"),
    ("one heard of late is not compared with the tick after it", HEARD, " or (i < len(ticks) and ticks[i][0] - t < period / 2)", ""),
    ("a quarter of the history is kept", HEARD, "ticks[1][0] < now - HISTORY", "ticks[1][0] < now - HISTORY / 4"),
    ("the history ends at the oldest tick heard of", HEARD, "forget(ticks, ticks[-1][0])", "forget(ticks, ticks[0][0])"),
    ("the tape is kept for 20 ms between two passes", RT, "maxlen=math.ceil(HISTORY * self.rate)", "maxlen=16"),
    ("the tape's ticks at the daemon's own time", RT, "self._heard.extend((t, s.pose) for t, s in timed)", "self._heard.extend((s.t_s, s.pose) for t, s in timed)"),
    ("the tape's ticks with the crank angles", RT, "self._heard.extend((t, s.pose) for t, s in timed)", "self._heard.extend((t, s.q_cmd) for t, s in timed)"),
    ("the telemetry's tick at the time it came", RT, "[(ts, snap.pose)]", "[(now, snap.pose)]"),
    ("the tape is mirrored only with a telemetry frame", RT, "            self._mirror_snap(snap)\n        self._mirror_tape()", "            self._mirror_snap(snap)\n            self._mirror_tape()"),
    ("the tape heard of is never let go", RT, "            self._heard.clear()\n", ""),
    ("the link time never counts as back", RT, "            self._timed = math.isfinite(ts)\n", "            self._timed = self._timed and math.isfinite(ts)\n"),
    ("the filter is told the oldest tick", MODES, "return host.ticks[-1][1] if", "return host.ticks[0][1] if"),
    ("the filter is told the tick 5 ms ago", MODES, "return host.ticks[-1][1] if host.ticks else", "return host.ticks[-5][1] if len(host.ticks) > 4 else"),
    ("on the way in the filter has the telemetry's", MODES, "self.expected, self.last = _told(host).copy(), t", "self.expected, self.last = host.setpoint.copy(), t"),
    ("the lag starts from the telemetry's", MODES, "self.expected += (_told(host) - self.expected)", "self.expected += (host.setpoint - self.expected)"),
    ("without a lag the telemetry's", MODES, "self.expected = _told(host).copy()\n", "self.expected = host.setpoint.copy()\n"),
    ("a frame with no pose leaves no sight of a frame", MODES, "                host.unposed += 1\n", "                host.unposed += 1\n                return\n"),
    ("a new ball does not start the filter afresh", MODES, '        if seen == "new":\n            self.est.restart()\n', ""),
    ("nobody is told of a sighting not taken", MODES, "        if self.on_sight is not None:\n", "        if self.on_sight is not None and took:\n"),
    ("a reading not taken is taken", MODES, "        if not took:\n            return f\n", ""),
    ("a stop has the average speed of the history", BRAKE, "(t0, x0), (t1, x1) = host.ticks[-2], host.ticks[-1]", "(t0, x0), (t1, x1) = host.ticks[0], host.ticks[-1]"),
    ("a stop has the slowest crank", BRAKE, "np.abs(np.degrees(q1 - q0)).max() / dt", "np.abs(np.degrees(q1 - q0)).min() / dt"),
    ("a hold stands by the ticks from before it", SESS, "if t > max(since, now - HISTORY)]", "if t > now - HISTORY]"),
    ("a hold stands by ticks of long ago", SESS, "if t > max(since, now - HISTORY)]", "if t > since]"),
    ("a hold stands after 20 ms", SESS, "STOOD_S = 0.04", "STOOD_S = 0.02"),
    ("a hold stands when its last tick does", SESS, "known[before - 1 :]", "known[-1:]"),
    ("a hold stands when the ticks inside the 40 ms do (calm-ball a13c8ecfe)", SESS, "known[before - 1 :]", "known[before:]"),
    ("a hold stands however short its ticks", SESS, "return before > 0 and np.allclose([p for _, p in known[before - 1 :]]", "return bool(known) and np.allclose([p for _, p in known[max(before - 1, 0) :]]"),
    ("a tick is in force 16 ticks", HOST, "return heard.at(self.ticks, t - LAG - 1e-12, 1 / self.rate)", "return heard.at(self.ticks, t - LAG - 1e-12, 16 / self.rate)"),
    ("the drives' lateness counts twice", HOST, "return heard.at(self.ticks, t - LAG - 1e-12,", "return heard.at(self.ticks, t - 2 * LAG - 1e-12,"),
    ("the simulator's host forgets nothing", HOST, "        heard.forget(self.ticks, t)\n", ""),
    ("a pose not known is home", HOST, "        if (pose := self.pose_at(t)) is None:\n            return None\n", "        if (pose := self.pose_at(t)) is None:\n            pose = ZERO\n"),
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
