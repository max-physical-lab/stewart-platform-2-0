"""Planted faults of the loop/opening lens (review, not for main): `uv run python tools/cl1_mutants.py [ID ...]`."""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RUN, READY = "host/served/rtrun.py", "host/session/ready.py"
LOOP = [
    ["tests/test_cal_sync.py", "-k", "not still_for_a_second"],
    ["tests/test_stop_rests.py", "-k", "not half_way and not runs_its_length"],
    ["tests/test_rtrun_host_died.py"],
    ["tests/test_cal_sync.py", "-k", "still_for_a_second"],
]
OPEN = [["tests/test_session_ready.py"], ["tests/test_realpowerup.py"], ["tests/test_supply_restore_dark_emu.py"], ["tests/test_realpowerup_emu.py"], ["tests/test_powerview.py"]]
PASS = [["tests/test_idlepark.py"], ["tests/test_cal_sync.py", "-k", "not still_for_a_second"]]
VIEW, REF = "host/safety/powerview.py", "host/base/refused.py"
FWD = "if (self.stop_pending() or self.cal_late is not None) and not isinstance(mode, Hold):"
RAISE = "            if cmd in self._unheard:\n                raise"
DARK = 'dark = len(legs) == wire.N and len(why) == 1 and s.machine.motor_supply() == "off"'
M = [
    ("O1-any-leg-is-dark", READY, "len(legs) == wire.N and", "bool(legs) and"),
    ("O2-dark-whatever-else-lacks", READY, "len(why) == 1 and ", ""),
    ("O3-unknown-supply-is-off", READY, '== "off"', '!= "on"'),
    ("O4-dark-names-no-leg", READY, "legs, lost)", "[] if dark else legs, lost)"),
    ("O5-never-early", READY, DARK, "dark = False"),
    ("O6-supply-read-once", READY, DARK, 'dark = len(legs) == wire.N and len(why) == 1 and (seen := globals().setdefault("_seen", {})).setdefault(id(s), s.machine.motor_supply()) == "off"'),
    ("O7-same-words-as-a-timeout", READY, '", the motor supply is off" if dark else f" after {timeout:g} s"', 'f" after {timeout:g} s"'),
    ("O8-an-unread-leg-still-moves", VIEW, "    return float(mag[reads].max()) if reads.any() else None", "    mag = mag[np.isfinite(mag)]\n    return float(mag.max()) if mag.size else None"),
    ("P1-late-zeros-do-not-pass", REF, "HOLD_ENDED, CAL_LATE})", "HOLD_ENDED})"),
    ("L1-never-dies", RUN, RAISE, "            if False:\n                raise"),
    ("L2-taken-does-not-clear", RUN, "        self._unheard.pop(cmd, None)\n        return True", "        return True"),
    ("L3-not-sent-again", RUN, "cur != self._last_cal or CAL_ZERO in self._unheard", "cur != self._last_cal"),
    ("L4-motion-keeps-the-lost-hold", RUN, '                self._unheard.pop("hold", None)', "                pass"),
    ("L5-a-hold-waits-too", RUN, FWD, "if (self.stop_pending() and not isinstance(mode, Hold)) or self.cal_late is not None:"),
    ("L6-lost-hold-not-again", RUN, "            self._held = None  # (no hold is told", "            pass  # (no hold is told"),
    ("L7-miss-taken-as-told", RUN, "            self._last_cal, self._told_cal = cur, cal", "            self._last_cal, self._told_cal = cur, cal\n        else:\n            self._last_cal = cur"),
    ("L8-no-row", RUN, "                self.log.add(row, why=str(e))", "                pass"),
    ("L9-one-count-for-both", RUN, "            if cmd in self._unheard:\n                raise", "            if self._unheard:\n                raise"),
    ("L10-dies-at-the-third", RUN, "            if cmd in self._unheard:\n                raise\n            self._unheard[cmd] = str(e)", '            if cmd in self._unheard and "again" in self._unheard[cmd]:\n                raise\n            self._unheard[cmd] = f"{e} again" if cmd in self._unheard else str(e)'),
    ("L11-waits-3-s", RUN, "client.rpc(cmd, *params, timeout_s=1.0)", "client.rpc(cmd, *params, timeout_s=3.0)"),
    ("L12-timeout-fatal-at-once", RUN, RAISE, "            if cmd in self._unheard or not isinstance(e, RtRpcRefused):\n                raise"),
    ("L13-exit-not-looked-for", RUN, "if (err := self.machine.reader_failed) is not None:", "if (err := None) is not None:"),
    ("L14-a-running-stream-goes-on", RUN, FWD, "if (self.stop_pending() or (self.cal_late is not None and mode is not self._stream)) and not isinstance(mode, Hold):"),
    ("L15-late-zeros-forget-the-trajectory", RUN, FWD + "\n", FWD + "\n                self._traj = self._traj if self.stop_pending() else None\n"),
    ("L16-hold-timed-though-lost", RUN, "            self._held = None  # (no hold is told", "            self._held, self._held_at = None, self.clock.now()  # (no hold is told"),
]


def one(test):
    try:
        r = subprocess.run(["uv", "run", "pytest", "-q", "-x", "-p", "no:cacheprovider", "-m", "not timing", *test], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return test, 1, "TIMEOUT 120 s"
    lines = [x for x in r.stdout.splitlines() if x.startswith(("FAILED", "ERROR"))]
    return test, r.returncode, (lines or r.stdout.splitlines()[-1:] or [r.stderr[-300:]])[0][:230]


def run(tests):
    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(one, tests))


if "fast" in sys.argv:  # (the ones the other files let through on the commit before)
    LOOP = LOOP[:1]
todo = [m for m in M if not sys.argv[1:] or m[0].split("-")[0] in sys.argv[1:] or "--check" in sys.argv]
for i, f, a, _ in todo:
    assert Path(f).read_text().count(a) == 1, (i, Path(f).read_text().count(a))
if "--check" in sys.argv:
    print(len(todo), "apply")
    sys.exit()
if "base" in sys.argv:
    for t, rc, said in run(LOOP) + run(OPEN):
        print("unchanged", t, rc, said, flush=True)
for i, f, a, b in todo:
    old = Path(f).read_text()
    Path(f).write_text(old.replace(a, b))
    try:
        red = [(t[0], said) for t, rc, said in run(PASS if f == REF else OPEN if f in (READY, VIEW) else LOOP) if rc]
    finally:
        Path(f).write_text(old)
    print("MUTANT", i, "killed: " + str(red) if red else "SURVIVED", flush=True)
