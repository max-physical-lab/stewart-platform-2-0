"""Planted faults of the zeros lens (review, not for main): `uv run python tools/cz1_mutants.py [ID ...]`; the fast tests run four files at a time."""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REF = "host/base/refused.py"
RUN, GATE, SES, REC = "host/served/rtrun.py", "host/cal/zerogate.py", "host/served/realsession.py", "host/served/recalibrate.py"
FAST = [
    ["tests/test_cal_sync.py", "-k", "not still_for_a_second"],
    ["tests/test_stop_rests.py"],
    ["tests/test_power_dispatch.py"],
    ["tests/test_recalibrate.py"],
    ["tests/test_idlepark.py", "-k", "not hub"],
    ["tests/test_rtrun_host_died.py"],
]
FWD = "if (self.stop_pending() or self.cal_late is not None) and not isinstance(mode, Hold):"
M = [
    ("key-hold", RUN, "self._unheard.get(CAL_ZERO)", 'self._unheard.get("hold")'),
    ("any-loss-raises", RUN, "            if cmd in self._unheard:\n                raise", "            if self._unheard:\n                raise"),
    ("heard-clears-all", RUN, "        self._unheard.pop(cmd, None)\n        return True", "        self._unheard.clear()\n        return True"),
    ("waits-30s", RUN, "client.rpc(cmd, *params, timeout_s=1.0)", "client.rpc(cmd, *params, timeout_s=30.0)"),
    ("home-not-gated", GATE, "or live.session.runner.cal_late or refuse", 'or (None if action == "move_home" else live.session.runner.cal_late) or refuse'),
    ("install-not-gated", GATE, "or live.session.runner.cal_late or refuse", "or (None if installing else live.session.runner.cal_late) or refuse"),
    ("admission-not-gated", GATE, "or live.session.runner.cal_late or refuse", "or (live.session.runner.cal_late if installing else None) or refuse"),
    ("recovery-forwarded", RUN, FWD, "if (self.stop_pending() or self.cal_late is not None and not zeros.recovering(mode)) and not isinstance(mode, Hold):"),
    ("go-sent-again", RUN, FWD + "\n                return", FWD + "\n                self._traj = None\n                return"),
    ("only-idle-holds", RUN, FWD, 'if (self.stop_pending() or self.cal_late is not None) and not (isinstance(mode, Hold) and mode.label == "idle"):'),
    ("enable-no-code", SES, 'raise refused_for("enable", late)', 'raise Refused(f"enable: {late}")'),
    ("reason-plain", RUN, '        return Reason(\n            f"the realtime daemon', '        return (lambda words, _code: words)(\n            f"the realtime daemon'),
    ("not-passing", REF, "HOLD_ENDED, CAL_LATE})", "HOLD_ENDED})"),
    ("mode-before-zeros", RUN, "            self._sync_cal_if_changed()\n            self.forward_mode()\n", "            self.forward_mode()\n            self._sync_cal_if_changed()\n"),
    ("resume-not-gated", SES, 'if action == "enable" and (late :=', 'if action == "enable" and self.host.power != "stopped" and (late :='),
    ("refusal-fatal", RUN, "            if cmd in self._unheard:\n                raise", "            if cmd in self._unheard or isinstance(e, RtRpcRefused):\n                raise"),
    ("recal-late-endless", REC, 'if e.code not in ("moving", CAL_LATE) or time.monotonic() > end:', 'if e.code != CAL_LATE and (e.code != "moving" or time.monotonic() > end):'),
    ("recal-not-waiting", REC, '("moving", CAL_LATE)', '("moving",)'),
    ("recal-unstoppable", REC, "        while True:\n            self._check()\n            try:\n                powerverb.energize", "        self._check()\n        while True:\n            try:\n                powerverb.energize"),
]


def one(test):
    try:
        r = subprocess.run(["uv", "run", "pytest", "-q", "-x", "-p", "no:cacheprovider", "-m", "not timing", *test], capture_output=True, text=True, timeout=100)
    except subprocess.TimeoutExpired:
        return test[0], 1, "TIMEOUT 100 s"
    lines = [x for x in r.stdout.splitlines() if x.startswith(("FAILED", "ERROR"))]
    return test[0], r.returncode, (lines or r.stdout.splitlines()[-1:] or [r.stderr[-300:]])[0][:200]


def run():
    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(one, FAST))


todo = [m for m in M if not sys.argv[1:] or m[0] in sys.argv[1:]]
for i, f, a, _ in todo:
    assert Path(f).read_text().count(a) == 1, (i, Path(f).read_text().count(a))
if "--check" in sys.argv:
    sys.exit()
for t, rc, said in run():
    print("unchanged", t, rc, said, flush=True)
for i, f, a, b in todo:
    old = Path(f).read_text()
    Path(f).write_text(old.replace(a, b))
    try:
        red = [(t, said) for t, rc, said in run() if rc]
    finally:
        Path(f).write_text(old)
    print("MUTANT", i, "killed: " + str(red) if red else "SURVIVED", flush=True)
