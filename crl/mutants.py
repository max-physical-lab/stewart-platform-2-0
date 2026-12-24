"""crl/mutants.py I/K: faults planted in the camera's life one at a time, share I of K, 4 at once. Each is run against the branch's own tests (FAST, then
the emulator's, EMU, when FAST sees nothing), then against the reader's (tests/test_camera_life.py, MINE). A line a mutant: who killed it.
CONTROL is the unmutated tree over the same three; a timeout counts as a kill only while the control has none."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
S, R, H, M, G, B, P = (
    "host/served/realsensor.py", "vision/remote.py", "host/served/realhold.py", "host/served/realmodes.py", "host/session/modegate.py",
    "host/served/realball.py", "host/served/realreport.py",
)  # fmt: skip
FAST = [f"tests/test_{n}.py" for n in ("camera_hold", "camera_lost", "balance_start", "realsensor", "sense_ball", "remote_sensor", "modegate", "modegate_reads", "hold_finish_thread", "trial_finish", "move_end_verdict", "watch_session_swap", "camera_replaced", "run_replaced")]
EMU = ["tests/test_real_modes_emu.py", "tests/test_real_camera_fault_emu.py", "-k", "camera"]
TRAIN = "tests/test_camera_train.py::test_any_order_of_starts_over_starts_streams_stops_and_breaks_ends_each_trial_once"
STORM = "tests/test_camera_life.py::test_any_order_of_looks_trials_breaks_and_stops_ends_each_trial_once_for_its_own_reason"
MINE = ["tests/test_camera_train.py", "tests/test_camera_edges.py", "tests/test_camera_life.py", *(f"--deselect={STORM}[{k}]" for k in range(1, 6)), *(f"--deselect={TRAIN}[{k}]" for k in range(1, 4))]
MUTANTS = [
    ("CONTROL", S, "", ""),
    # the tick's camera pass: the fault, who is stopped for it, what is said
    ("a broken camera keeps a lingering look while a run holds it", S, "    sensor.told = why\n    sensor.unlinger()\n", "    sensor.told = why\n    sensor.runs or sensor.unlinger()\n"),
    ("the mode stopped for the camera goes to the zero pose", S, "        runner.host.mode = stop_mode(runner.host)\n", "        from host.session.host import Hold as H0\n        runner.host.mode = H0()\n"),
    ("a mode is stopped for the camera only when nobody else holds it", S, "    if drives := runner.host.mode is not None", "    if drives := sensor.runs < 2 and runner.host.mode is not None"),
    ("a loss with no mode on it is said nowhere", S, "(drives or why != sensor.told)", "drives"),
    ("the same loss is said at each tick", S, "(drives or why != sensor.told)", "True"),
    ("a second loss for the same reason is not said", S, "        if frames:\n            sensor.told = None\n", ""),
    ("the tick keeps no reason for the look", S, "    sensor.told = why\n", ""),
    # the sensor
    ("a camera broken before its first frame is said opening", S, '        if self.fault is not None:\n            return "dead"\n        if self.held is not None and (phase := self.held.phase) != "live":\n            return phase', '        if self.held is not None and (phase := self.held.phase) != "live":\n            return phase\n        if self.fault is not None:\n            return "dead"'),
    ("a new connection's age is counted from the old one's last frame", S, "            self.last = self.clock()\n        sensor.acquire()", "        sensor.acquire()"),
    ("a new connection keeps the old one's still outlines", S, "            self.still = None  # a new subscription", "            pass  # a new subscription"),
    ("a run is not counted", S, "        self._count(1)\n", ""),
    ("the end of a run is not counted", S, "        if self.ended is not None:\n            self.ended()\n", ""),
    ("a hold can be let go twice", S, "            self.done = True\n        if self.ended", "        if self.ended"),
    ("a newer look leaves the older one's hold", S, "        timer.start()\n        self._end(old)", "        timer.start()"),
    ("the session's end leaves the look's hold", S, "    def close(self) -> None:\n        self.unlinger()\n", "    def close(self) -> None:\n"),
    ("the session's end leaves the connection", S, "        self.unlinger()\n        self.sensor.stop()", "        self.unlinger()"),
    ("the frames of a camera are read on after its fault", S, "        if self.fault is not None:\n            return []\n        try:", "        try:"),
    # the subscription
    ("a holder's release closes it under the others", R, "None if self.wants else self._leave()", "self._leave()"),
    ("the last release decides in one step and closes in another", R, "            sock = None if self.wants else self._leave()\n        _close(sock)", "            last = not self.wants\n        if last:\n            with self.lock:\n                sock = self._leave()\n            _close(sock)"),
    ("an open given up is said to be over in a later step", R, ["            self.opening = False  # (in one section with what came of it: the next holder has it, or opens one)\n", "            self._connect()\n        except"], ["", "            self._connect()\n            with self.lock:\n                self.opening = False\n        except"]),
    ("an open that came through is still said to be under way", R, "            self.opening = False  # (in one section with what came of it: the next holder has it, or opens one)\n", ""),
    ("an open that failed is still said to be under way", R, "self.opening, self.open_error = False, f", "self.open_error = f"),
    ("a failure that is no socket's is not said", R, "        except Exception as e:  # noqa: BLE001 the holder's to read", "        except (OSError, RuntimeError, ValueError) as e:  # noqa: BLE001 the holder's to read"),
    ("a closed connection's reader still speaks: the generation stands", R, "        self.gen += 1\n        sock, self.sock", "        sock, self.sock"),
    ("a closed connection's reader can fail the new one", R, "            if gen == self.gen and not self.stopped and self.error is None:", "            if not self.stopped and self.error is None:"),
    ("a closed connection's frames wait for the next holder", R, "        self.queue.clear()\n        self.anchor", "        self.anchor"),
    ("a closed connection's error stays", R, "Anchor(), -np.inf, None\n        return sock", "Anchor(), -np.inf, self.error\n        return sock"),
    ("a closed connection's reader is left blocked", R, "        sock.shutdown(socket.SHUT_RDWR)  # (its reader may be blocked in a read)", "        pass"),
    ("a new connection is live before its first frame (both)", R, ["self.sock, None, None, False\n", "sock, rd, info, False\n"], ["self.sock, None, None, self.flowing\n", "sock, rd, info, self.flowing\n"]),
    ("an open nobody waits for any more stays", R, "            if self.stopped or self.wants == 0:", "            if self.stopped:"),
    ("the next open says the last one's failure", R, "            self.opening, self.open_error = True, None", "            self.opening = True"),
    ("a stale frame of a closed connection is taken", R, "            if gen != self.gen:\n                return\n            if not self.flowing", "            if not self.flowing"),
    ("a stopped sensor can be opened", R, "            self.stopped = True\n", ""),
    ("the session's end leaves the socket", R, "thread, sock = self.thread, self._leave()", "thread, sock = self.thread, None"),
    # the trial's end
    ("a trial's end leaves its hold on the camera", H, "        cam.release()  # (the camera's subscription", "        pass  # (the camera's subscription"),
    ("a trial that ended stands", H, "    live.trials.trial = live.trials.meter = None\n", ""),
    ("the watchdog finds the camera's loss and does nothing", H, "live.started_hold, m) or short\n", "live.started_hold, m)\n"),
    ("a trial whose time was up is told as done", H, "    if live.trials.trial is None or camera is None", "    if live.trials.trial is None or live.trials.trial.over(s.host.t) or camera is None"),
    ("the loss of the camera ends the trial with no reason", H, "            live._finishing = None\n            live.hold(why)\n        elif (\n            lost and running", "            live._finishing = None\n            live.hold(None if why.startswith('the camera') else why)\n        elif (\n            lost and running"),
    ("the end for the camera keeps the balance's label", H, "            live._finishing = None\n            live.hold(why)\n        elif (\n            lost and running", "            live._finishing = None\n            live.hold(why, label=None)\n        elif (\n            lost and running"),
    ("the verdict does not say why the camera stopped", H, '    return f"the camera stopped: {camera.fault}"', '    return "the camera stopped"'),
    ("the trial installed does not take the camera's hold", M, "            live.trials.camera = (\n                hold", "            _ = (\n                hold"),
    ("a refused start leaves its hold", M, "                hold.release()\n            raise", "                pass\n            raise"),
    ("a trial that runs loses its camera when its start is over", M, "                hold is not None and live.trials.camera is not hold\n", "                hold is not None\n"),
    # where a run is replaced, fails half way or goes with its session
    ("train: what makes way for a trial with no recording is not ended", H, "    return live.trials.trial is not None or live.recs.recording is not None\n", "    return live.recs.recording is not None\n"),
    ("train: a stream over a trial does not end it", "host/served/reallive.py", "            self.make_way(s, why, given)\n", ""),
    ("train: a trial over a trial does not end it", M, "        live.make_way(s, why := f\"a {p.request.mode} trial took its place\", given)\n", "        why = f\"a {p.request.mode} trial took its place\"\n"),
    ("train: the old trial's end lets the new one's camera go", M, "        refuse_second_tap(live, rec)\n        live.make_way", "        refuse_second_tap(live, rec)\n        live.trials.camera = hold\n        live.make_way"),
    ("train: a start that fails half way is not ended", M, '            live.make_way(s, f"its start failed: {e}", given)  # (what of the trial was on already)\n', ""),
    ("train: a session that goes leaves its trial", H, "    for part in (lambda: realsessionrec.finish(live, CLOSED), lambda: _close_run(live, s)):", "    for part in (lambda: realsessionrec.finish(live, CLOSED),):"),
    ("train: the replaced trial is told as done", H, "tr.over(s.host.t) and why is None", "why is not None"),
    # what is said, and the look
    ("the readiness says live of a dead camera", G, '        camera="none" if sensor is None else sensor.state,', '        camera="none" if sensor is None else ("live" if sensor.state == "dead" else sensor.state),'),
    ("the readiness takes a dead camera for one that can be opened", G, 'snap.camera not in ("live", "idle", "opening")', 'snap.camera not in ("live", "idle", "opening", "dead")'),
    ("a refused look keeps its hold", B, "        hold.release()\n        return {\"why\": why}", "        return {\"why\": why}"),
    ("a look whose camera stopped says only that no frame came", B, "sensor.told or f", "f"),
]  # fmt: skip


def pytest(tree: Path, tests: list[str], limit: float, name: str) -> str:
    try:
        r = subprocess.run(["timeout", "-k", "5", str(limit), str(ROOT / ".venv/bin/python"), "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "-m", "not timing", *tests], cwd=tree, capture_output=True, text=True, env={**os.environ, "SP2_NO_JOBDESK": "cloud", "PYTHONPATH": str(tree)})
    except OSError as e:
        return f"BROKEN {e}"
    hit = [x for x in r.stdout.splitlines() if x.startswith(("FAILED tests/", "ERROR tests/"))]
    log = Path(os.environ.get("OUT", "/tmp")) / (re.sub(r"[^a-z0-9]+", "-", name.lower())[:90] + ".log")
    if r.returncode:
        log.write_text((r.stdout + r.stderr)[-60000:])
    if r.returncode == 0:
        return "survived"
    return f"{'KILLED' if r.returncode == 1 and hit else 'TIMEOUT' if r.returncode in (124, 137) else f'RC{r.returncode}'} by {hit[0][7:140] if hit else (r.stdout + r.stderr)[-200:]!r}"


def one(m) -> str:
    name, path, old, new = m
    tree = Path(tempfile.mkdtemp(prefix="mut-")) / "t"
    shutil.copytree(ROOT, tree, symlinks=True, ignore=shutil.ignore_patterns("node_modules", ".git", "run-out", ".venv"))
    try:
        (tree / ".git").symlink_to(ROOT / ".git")  # (the emulator's daemon is looked up by HEAD's key)
        f = tree / path
        for a, b in zip(*(([x] if isinstance(x, str) else x) for x in (old, new))):
            if a:
                f.write_text(f.read_text().replace(a, b))
        said = [f"{'':2}{name}"]
        fast = pytest(tree, FAST, 400, f"{name} fast")
        said.append(f"fast: {fast}")
        if fast == "survived":
            said.append(f"emu: {pytest(tree, EMU, 900, f"{name} emu")}")
            said.append(f"mine: {pytest(tree, MINE, 500, f"{name} mine")}")
        return " | ".join(said)
    finally:
        shutil.rmtree(tree.parent, ignore_errors=True)


if __name__ == "__main__":
    bad = [(n, c) for n, p, o, _ in MUTANTS for a in ([o] if isinstance(o, str) else o) if a and (c := (ROOT / p).read_text().count(a)) != 1]
    if bad:
        sys.exit(f"do not apply once: {bad}")
    if len(sys.argv) < 2:
        print(len(MUTANTS), "apply")
        sys.exit()
    i, k = map(int, sys.argv[1].split("/"))
    only = os.environ.get("CRL_ONLY", "").replace("_", " ").split("+")
    mine = [MUTANTS[0], *[m for m in MUTANTS[1:] if any(o in m[0] for o in only)][i - 1 :: k]]
    with ThreadPoolExecutor(4) as ex:
        for line in ex.map(one, mine):
            print(line, flush=True)
