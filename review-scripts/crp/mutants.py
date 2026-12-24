"""Mutants of the joined branch train-camera, d13e10efc: core/threadqos.py, the camera's fault, the watchdog, their timers. From the root of a clean throwaway checkout:
    python review-scripts/crp/mutants.py quick|emu|mac K/N [ID …]     (--check: only that every text is there once)
Every task first runs its tests unchanged; a mutant is judged by a process of its own over the same tests. Prints one line per mutant."""

import os
import subprocess
import sys
import time
from pathlib import Path

HOLD, SENS, REM = "host/served/realhold.py", "host/served/realsensor.py", "vision/remote.py"
GATE, MODES, REP, LIVE, RUN = "host/session/modegate.py", "host/served/realmodes.py", "host/served/realreport.py", "host/served/reallive.py", "host/served/rtrun.py"
QOS, JS = "core/threadqos.py", "web/control/routinefacts.js"
T_HOLD, T_SENS, T_BALL = "tests/test_camera_hold.py", "tests/test_realsensor.py", "tests/test_sense_ball.py"
T_START, T_GATE, T_READS, T_WATCH, T_REM = "tests/test_balance_start.py", "tests/test_modegate.py", "tests/test_modegate_reads.py", "tests/test_certify_watch.py", "tests/test_remote_sensor.py"
ORDER = "tests/test_camera_lost_order.py"  # (mine)
CAM = [T_HOLD, T_SENS, T_BALL, T_START, T_REM, "tests/test_camera_replaced.py", "tests/test_run_replaced.py", ORDER]
EMU = ["tests/test_real_camera_fault_emu.py", "tests/test_real_modes_emu.py"]
NODE = ["tests/replay_kinds.test.mjs"]
ROLE, MAC = ["tests/test_threadqos_role.py"], ["tests/test_thread_qos.py"]
STOPS = "    if drives := runner.host.mode is not None and runner.host.mode.frame is not None:\n"
LOGS = "    if runner.log is not None and (drives or why != sensor.told):"
FAULT = "return self.broke if self.held is None else self.held.error"
ANY = "live.trials.trial is None or camera is None or camera.fault is None or not isinstance(s.host.mode, Hold)"
SHORT = "return dropped or late or camera_lost(live, s)"
WARN = 'jsonlog.event(log, logging.WARNING, "threadqos_priority", why)'
AGE, DROPPED = "tests/test_command_age.py", "tests/test_daemon_dropped.py"
M = [  # (id, [(file, text, what it becomes)], tests)
    # the watchdog
    ("lost-only-in-time", [(HOLD, ANY, "live.trials.trial is None or live.trials.trial.over(s.host.t) or camera is None or camera.fault is None or not isinstance(s.host.mode, Hold)")], CAM),
    ("lost-no-fault", [(HOLD, ANY, "live.trials.trial is None or camera is None or not isinstance(s.host.mode, Hold)")], CAM),
    ("lost-any-mode", [(HOLD, ANY, "live.trials.trial is None or camera is None or camera.fault is None")], CAM),
    ("lost-no-trial", [(HOLD, ANY, "camera is None or camera.fault is None or not isinstance(s.host.mode, Hold)")], CAM),
    ("lost-never", [(HOLD, 'return f"the camera stopped: {camera.fault}"', "return None")], CAM),
    ("cut-short-circuit", [(HOLD, "    dropped, late = daemon_dropped(s.machine, s.runner, mode), s.runner.command_age.take(mode)\n    " + SHORT, "    return daemon_dropped(s.machine, s.runner, mode) or s.runner.command_age.take(mode) or camera_lost(live, s)")], [*CAM, AGE]),
    ("cut-camera-first", [(HOLD, SHORT, "return camera_lost(live, s) or dropped or late")], [*CAM, AGE]),
    ("cut-no-late", [(HOLD, SHORT, "return dropped or camera_lost(live, s)")], [*CAM, AGE]),
    ("cut-no-dropped", [(HOLD, SHORT, "return late or camera_lost(live, s)")], [*CAM, DROPPED]),
    ("watch-camera-before-trip", [(HOLD, "why := broken(s, trip, cut, by, live.started_hold, m) or short", "why := short or broken(s, trip, cut, by, live.started_hold, m)")], CAM),
    ("watch-never-short", [(HOLD, "live.started_hold, m) or short", "live.started_hold, m)")], CAM),
    ("watch-one-hz", [(LIVE, "WATCH_HZ = 20 ", "WATCH_HZ = 1 ")], CAM),
    ("sync-five-hz", [(RUN, "SYNC_HZ, POSE_TTL_S = 8192, 200.0, 0.05", "SYNC_HZ, POSE_TTL_S = 8192, 5.0, 0.05")], CAM),
    ("dead-after-5s", [(REM, "DEAD_AFTER_S = 0.5 ", "DEAD_AFTER_S = 5.0 ")], CAM),
    ("stale-after-5s", [(SENS, "STALE_S = 0.25", "STALE_S = 5.0")], CAM),
    # the tick
    ("tick-stops-any-mode", [(SENS, STOPS, "    if drives := runner.host.mode is not None:\n")], CAM),
    ("tick-never-stops", [(SENS, "        runner.host.mode = stop_mode(runner.host)\n", "        pass\n")], CAM),
    ("tick-stops-once", [(SENS, STOPS, "    if drives := runner.host.mode is not None and runner.host.mode.frame is not None and sensor.told is None:\n")], CAM),
    ("tick-logs-each-pass", [(SENS, LOGS, "    if runner.log is not None:")], CAM),
    ("tick-logs-a-mode-only", [(SENS, LOGS, "    if runner.log is not None and drives:")], CAM),
    ("tick-logs-each-loss-once", [(SENS, LOGS, "    if runner.log is not None and why != sensor.told:")], CAM),
    ("tick-told-never-cleared", [(SENS, "            sensor.told = None\n", "            pass\n")], CAM),
    ("tick-told-cleared-without-frames", [(SENS, "        if frames:\n            sensor.told = None\n", "        sensor.told = None\n")], CAM),
    ("tick-told-not-kept", [(SENS, "    sensor.told = why\n", "")], CAM),
    ("tick-keeps-look", [(SENS, "    sensor.told = why\n    sensor.unlinger()\n", "    sensor.told = why\n")], CAM),
    # the fault
    ("fault-the-open-cameras", [(SENS, FAULT, "return self.broke")], CAM),
    ("fault-of-held-never", [(SENS, FAULT, "return self.broke if self.held is None else None")], CAM),
    ("fault-of-open-forgotten", [(SENS, '                self.broke = f"{type(e).__name__}: {e}"', "                pass")], CAM),
    ("fault-kept-for-held", [(SENS, "            if self.held is None:  # (a held", "            if True:  # (a held"), (SENS, FAULT, "return self.broke or (None if self.held is None else self.held.error)")], CAM),
    ("error-outlives-connection", [(REM, "self.anchor, self.last_t, self.error = Anchor(), -np.inf, None", "self.anchor, self.last_t = Anchor(), -np.inf")], CAM),
    ("state-phase-first", [(SENS, "        if self.fault is not None:\n            return \"dead\"\n        if self.held is not None and (phase := self.held.phase) != \"live\":\n            return phase", "        if self.held is not None and (phase := self.held.phase) != \"live\":\n            return phase"), (SENS, "        return \"stale\" if self.age", "        if self.fault is not None:\n            return \"dead\"\n        return \"stale\" if self.age")], CAM),
    ("wait-ignores-fault", [(SENS, "            if self.fault is not None:\n                return self.fault\n", "")], CAM),
    ("wait-ignores-refusal", [(SENS, "            if self.held is not None and self.held.open_error is not None:\n                return self.held.open_error\n", "")], CAM),
    ("poll-reads-a-dead-one", [(SENS, "        if self.fault is not None:\n            return []\n", "")], CAM),
    ("held-anything", [(SENS, "sensor if isinstance(sensor, Holdable) else None", "sensor")], CAM),
    ("open-flag-kept", [(REM, "            self.opening = False  # (in one section", "            pass  # (in one section")], CAM),
    ("open-failure-keeps-flag", [(REM, "self.opening, self.open_error = False, f", "self.open_error = f")], CAM),
    ("leave-keeps-frames", [(REM, "        self.queue.clear()\n        self.anchor, self.last_t, self.error", "        self.anchor, self.last_t, self.error")], CAM),
    ("leave-same-generation", [(REM, "        self.gen += 1\n        sock, self.sock", "        sock, self.sock")], CAM),
    ("close-no-shutdown", [(REM, "        sock.shutdown(socket.SHUT_RDWR)  # (its", "        pass  # (its")], CAM),
    # a trial that takes another's place
    ("replaced-keeps-its-camera", [(HOLD, "    if cam is not None:\n        cam.release()  # (the", "    if False:\n        cam.release()  # (the")], CAM),
    ("replaced-not-ended", [(MODES, 'live.make_way(s, why := f"a {p.request.mode} trial took its place", given)', 'why = f"a {p.request.mode} trial took its place"')], CAM),
    ("start-frees-the-new-camera", [(MODES, "hold is not None and live.trials.camera is not hold", "hold is not None")], CAM),
    ("start-forgets-its-camera", [(MODES, "            live.trials.camera = (\n                hold  #", "            live.trials.camera = (\n                None  #")], CAM),
    ("start-waits-for-no-camera", [(MODES, "if (why := s.runner.sensor.wait_ready()) is not None:", "if False:")], CAM),
    ("start-holds-late", [(MODES, "            s.runner.sensor.hold() if s.runner.sensor is not None else None\n", "            None\n")], CAM),
    # who reads it
    ("gate-no-reason", [(GATE, ' + ("" if snap.camera_why is None else f": {snap.camera_why}")', "")], [T_GATE, T_READS]),
    ("gate-reason-not-read", [(GATE, "camera_why=None if sensor is None else sensor.fault,", "camera_why=None,")], [T_GATE, T_READS]),
    ("gate-dead-is-live", [(GATE, 'camera="none" if sensor is None else sensor.state,', 'camera="none" if sensor is None else "live",')], [T_GATE, T_READS]),
    ("start-ignores-camera", [(MODES, "if (why := s.runner.sensor.wait_ready()) is not None:", "if (why := s.runner.sensor.wait_ready()) is not None and not why:")], CAM),
    ("look-no-reason", [("host/served/realball.py", "sensor.told or f", "f")], CAM),
    ("page-not-a-fault", [(JS, "|the camera stopped)", ")")], NODE),
    # the priority (tests of any system, then macOS's own)
    ("role-throttled", [(QOS, "TASK_DEFAULT_APPLICATION = 1, 7", "TASK_DEFAULT_APPLICATION = 1, 5")], ROLE),
    ("role-background", [(QOS, "TASK_DEFAULT_APPLICATION = 1, 7", "TASK_DEFAULT_APPLICATION = 1, 2")], ROLE),
    ("role-foreground", [(QOS, "TASK_DEFAULT_APPLICATION = 1, 7", "TASK_DEFAULT_APPLICATION = 1, 1")], ROLE),
    ("role-other-policy", [(QOS, "TASK_DEFAULT_APPLICATION = 1, 7", "TASK_DEFAULT_APPLICATION = 2, 7")], ROLE),
    ("role-no-count", [(QOS, "ctypes.byref(role), 1)", "ctypes.byref(role), 0)")], ROLE),
    ("raise-never", [(QOS, "        _raise()\n", "")], ROLE),
    ("raise-for-every-kind", [(QOS, '    if kind != "real":\n        return []\n', '    if kind != "real":\n        _raise()\n        return []\n')], ROLE),
    ("raise-on-linux-too", [(QOS, '    if sys.platform == "darwin":\n        _raise()\n', '    _raise()\n    if sys.platform == "darwin":\n')], ROLE),
    ("class-interactive", [(QOS, "USER_INITIATED = 0x19", "USER_INITIATED = 0x21")], ROLE),
    ("class-default", [(QOS, "USER_INITIATED = 0x19", "USER_INITIATED = 0x15")], ROLE),
    ("class-of-main-dropped", [(QOS, "    took = set_class(USER_INITIATED)", "    took = True")], ROLE),
    ("class-of-threads-dropped", [(QOS, "is itself a call event)\n    set_class(USER_INITIATED)", "is itself a call event)")], ROLE),
    ("hook-dropped", [(QOS, "        threading.setprofile(_first_event)\n", "")], ROLE),
    ("hook-every-call", [(QOS, "    sys.setprofile(None)  # (once", "    pass  # (once")], ROLE),
    ("warn-silent", [(QOS, WARN, "pass")], ROLE),
    ("warn-as-info", [(QOS, WARN, WARN.replace("WARNING", "INFO"))], ROLE),
    ("warn-raises", [(QOS, WARN, "raise OSError(why)")], ROLE),
    ("warn-on-refusal-only", [(QOS, "if (got := priority()) is None or got < PRIORITY:", "if (got := priority()) is not None and rc:")], ROLE),
    ("warn-below-default-only", [(QOS, "PRIORITY = 37 ", "PRIORITY = 31 ")], ROLE),
    ("warn-unread-is-fine", [(QOS, "if (got := priority()) is None or got < PRIORITY:", "if (got := priority()) is not None and got < PRIORITY:")], ROLE),
    ("read-before-raise", [(QOS, "    took = set_class(USER_INITIATED)\n    if (got := priority()) is None", "    got = priority()\n    took = set_class(USER_INITIATED)\n    if got is None")], ROLE),
    ("read-current-not-base", [(QOS, "INFO_WORDS, PRIORITY_AT = 5, 28, 10", "INFO_WORDS, PRIORITY_AT = 5, 28, 9")], ROLE),
    ("status-no-priority", [("vision/camd.py", '"priority": threadqos.priority(),', '"priority": None,')], [*ROLE, "tests/test_camd.py"]),
]
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "SP2_NO_JOBDESK": "a reviewer's throwaway checkout"}


def run(files: list[str]) -> tuple[int, str]:
    """The files by the repo's own runners, all tiers but timing -> (exit code, its last lines)."""
    if files[0].endswith(".mjs"):
        cmd = ["sh", "tools/node-test.sh", *files]
    else:
        cmd = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "-m", "not timing", *files]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900, env=ENV)
    except subprocess.TimeoutExpired:
        return 1, "over 15 minutes"
    said = [x for x in (r.stdout + r.stderr).splitlines() if x.startswith(("FAILED", "ERROR", "E  ", "not ok")) or " passed" in x or " failed" in x]
    return r.returncode, " | ".join(x.strip()[:220] for x in said[-3:])


def main() -> int:
    kind, part, *ids = [a for a in sys.argv[1:] if a != "--check"]
    k, n = (int(x) for x in part.split("/"))
    all_ = [(i, e, t) for i, e, t in M if (not ids or i in ids)]
    if kind == "emu":  # (what the tests above cannot run: the same lines over the emulator)
        all_ = [(i, e, EMU) for i, e, t in all_ if t[:1] not in (ROLE, NODE)]
    elif kind == "mac":
        all_ = [(i, e, MAC) for i, e, t in all_ if t[:1] == ROLE]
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
