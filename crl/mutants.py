"""crl/mutants.py I/K: faults planted in the reopening's life one at a time, share I of K, 3 at once. Run against the branch's own tests, then the reader's."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V, C, U, S, R, RS = "vision/uvc.py", "vision/camd.py", "vision/camd_uds.py", "vision/camd_seconds.py", "vision/remote.py", "host/served/realsensor.py"
OWN = [f"tests/test_{n}.py" for n in ("uvc", "camd_uds", "camd", "camd_wait", "remote_sensor", "realsensor", "sense_ball", "thread_qos", "cpuuse")]
T = "tests/test_beat_life.py::test_"
MINE = [T + x for x in (
    "a_trial_gets_the_camera_or_a_reason_and_the_next_one_gets_it[4-quiet-rest]", "a_trial_gets_the_camera_or_a_reason_and_the_next_one_gets_it[3-slow-rest]",
    "a_trial_gets_the_camera_or_a_reason_and_the_next_one_gets_it[1-quiet-a trial]", "a_subscriber_that_leaves_while_the_camera_is_opened_again_leaves_nothing[0.4]",
    "a_subscriber_that_leaves_while_the_camera_is_opened_again_leaves_nothing[1.3]", "camd_answers_the_hub_while_it_opens_again_and_again",
    "what_is_asked_of_camd_meanwhile_waits_for_it_and_camd_goes_home_after[/profile?name=calibration]", "what_is_asked_of_camd_meanwhile_waits_for_it_and_camd_goes_home_after[/stop]",
    "a_camera_that_does_not_come_back_from_a_reopening_ends_camd_and_the_next_one_serves", "no_thread_of_the_seconds_log_outlives_its_subscriber",
    "any_order_of_trials_looks_and_reads_leaves_one_camera_at_home[0]",
)]
MUTANTS = [
    ("CONTROL", V, "", ""),
    ("the bunched stream is not closed before the next is opened", V, "        src.close()\n        reopened += 1", "        reopened += 1"),
    ("the closing comes after the next opening's start", V, "        src.close()\n        reopened += 1", "        __import__('threading').Timer(0.05, src.close).start()\n        reopened += 1"),
    ("no end to the reopenings", V, "        if reopened == REOPENS:", "        if False:"),
    ("one reopening more", V, "        if reopened == REOPENS:", "        if reopened > REOPENS:"),
    ("the last one is closed and handed over", V, '            event(_LOG, logging.WARNING, "camera_bunched"', '            src.close()\n            event(_LOG, logging.WARNING, "camera_bunched"'),
    ("the exposure is set on the first opening alone", V, "        if exposure_ms is not None or gain is not None:\n            src.info", "        if not reopened and (exposure_ms is not None or gain is not None):\n            src.info"),
    ("the board stream is looked at too", V, "        if fps < FAST_FPS:\n            return src\n", ""),
    ("the count of reopenings is not said", V, '        src.info["reopened"] = reopened\n', ""),
    ("the look takes a second", V, "LOOK_S = 0.2", "LOOK_S = 1.0"),
    ("a reopening that fails is tried for ever", V, "        src = open_camera(None, fps)\n", "        try:\n            src = open_camera(None, fps)\n        except Exception:\n            continue\n"),
    ("a reopening that fails hands over the closed stream", V, "        src = open_camera(None, fps)\n", "        try:\n            src = open_camera(None, fps)\n        except Exception:\n            return src\n"),
    ("the profile is switched with no lock", C, "        with self.profile_lock:\n            return self._set_profile(name)", "        if True:\n            return self._set_profile(name)"),
    ("the status waits for the opening", C, "        try:\n            src = self.open_src(name)\n", "        try:\n            with self.lock:\n                src = self.open_src(name)\n"),
    ("the new stream is not put in the old one's place", C, "        with self.lock:\n            self.src = src\n        self._start_grab()\n        return", "        self._start_grab()\n        return"),
    ("the new stream has no reader", C, "            self.src = src\n        self._start_grab()\n        return", "            self.src = src\n        return"),
    ("an opening that fails does not end camd", C, "            self._die(gen, repr(e))\n            return {\"ok\": False", "            return {\"ok\": False"),
    ("the old stream's end ends camd", C, "            if gen != self.gen or self.dead:\n                return\n            self.dead", "            if self.dead:\n                return\n            self.dead"),
    ("a subscriber that failed is still counted", U, "                with self.lock:\n                    self.subs -= 1\n", "                with self.lock:\n                    self.subs -= sensor is not None\n"),
    ("the last one leaving leaves the ball stream on", U, '                            self.camd.set_profile("board")', "                            pass"),
    ("each subscriber opens the camera anew", U, "                if self.subs == 0:\n                    try:\n                        self.camd.set_profile(\"ball\")", "                if True:\n                    try:\n                        self.camd.set_profile(\"ball\")"),
    ("the first of two leaving takes the camera away", U, "                    if self.subs == 0:\n                        try:\n                            self.camd.set_profile(\"board\")", "                    if True:\n                        try:\n                            self.camd.set_profile(\"board\")"),
    ("ok is said before the opening", U, "            with self.lock:\n                if self.subs == 0:\n                    try:\n", "            send(conn, {\"op\": \"ok\", \"info\": self.camd.src.info, \"clock\": \"monotonic\"})\n            with self.lock:\n                if self.subs == 0:\n                    try:\n"),
    ("the count of subscribers has no lock while the camera opens", U, "            with self.lock:\n                if self.subs == 0:\n                    try:\n", "            if True:\n                if self.subs == 0:\n                    try:\n"),
    ("a sensor is not stopped at its subscriber's end", U, "                if sensor is not None:\n                    sensor.stop()\n", ""),
    ("the tap stays", U, "                self.camd.untap(tap)\n", ""),
    ("the seconds are logged for ever", S, "    while not sensor.stop_flag.wait(EVERY_S):", "    while not sensor.stop_flag.wait(EVERY_S) or True:"),
    ("the seconds' thread holds the subscriber up", U, 'threading.Thread(target=camd_seconds.log, args=(sensor,), daemon=True, name="ball-seconds").start()', "camd_seconds.log(sensor)"),
    ("the hub waits 3 s for the answer", R, "SUBSCRIBE_S = 5.0", "SUBSCRIBE_S = 3.0"),
    ("the hub waits for ever for the answer", R, "            sock.settimeout(SUBSCRIBE_S)\n", ""),
    ("a run waits less for its frame than for the answer", RS, "READY_S = 6.0", "READY_S = 3.0"),
]


AGAIN = ("CONTROL", "an opening that fails does not", "a subscriber that failed", "a reopening that fails is", "a reopening that fails hands", "the profile is switched", "the hub waits 3 s",
    "each subscriber opens", "the status waits", "the first of two", "the hub waits for ever", "a run waits less", "the count of subscribers", "the tap stays")
if len(sys.argv) > 3:
    MUTANTS = [m for m in MUTANTS if m[0].startswith(AGAIN)]


def sub(text, old, new):
    assert text.count(old) == 1, (text.count(old), old)
    return text.replace(old, new)


def run(tree, args, limit):
    env = {**os.environ, "SP2_NO_JOBDESK": "cloud session: no jobdesk", "UV_PROJECT_ENVIRONMENT": str(ROOT / ".venv"), "PYTHONPATH": str(tree)}
    try:
        p = subprocess.run([str(ROOT / ".venv/bin/python"), "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "-m", "not timing", *args], cwd=tree, env=env, capture_output=True, text=True, timeout=limit)
    except subprocess.TimeoutExpired:
        return "TIMEOUT"
    last = [x for x in p.stdout.splitlines() if re.search(r"(passed|failed|error)", x)]
    failed = [x[:170] for x in p.stdout.splitlines() if x.startswith(("FAILED", "ERROR"))]
    why = [x[:200] for x in p.stdout.splitlines() if x.startswith("E  ")]
    return "ok " + (last[-1] if last else "?") if p.returncode == 0 else f"KILLED {failed[:1] or p.stdout[-300:]} {why[:2]}"


def one(m):
    name, file, old, new = m
    tree = Path(tempfile.mkdtemp())
    subprocess.run(f"git -C {ROOT} archive HEAD | tar x -C {tree}", shell=True, check=True)
    subprocess.run("git init -q . && git add -A && git -c user.name=x -c user.email=x@x -c core.hooksPath=/dev/null commit -qm x", shell=True, check=True, cwd=tree)
    for d in ("web/assets", "node_modules"):
        if (ROOT / d).exists():
            (tree / d).parent.mkdir(exist_ok=True)
            shutil.rmtree(tree / d, ignore_errors=True)
            (tree / d).symlink_to(ROOT / d)
    if old:
        f = tree / file
        f.write_text(sub(f.read_text(), old, new))
    own = run(tree, OWN, 200)
    mine = run(tree, MINE, 280) if name == "CONTROL" or own.startswith("ok") else "-"
    print(f"{name}\n    own: {own}\n    mine: {mine}", flush=True)
    shutil.rmtree(tree, ignore_errors=True)


if __name__ == "__main__":
    i, k = map(int, sys.argv[1].split("/"))
    for _, f, a, _b in MUTANTS:
        assert not a or (ROOT / f).read_text().count(a) == 1, (f, a)
    with ThreadPoolExecutor(int(sys.argv[2]) if len(sys.argv) > 2 else 4) as ex:
        list(ex.map(one, MUTANTS[i - 1 :: k]))
