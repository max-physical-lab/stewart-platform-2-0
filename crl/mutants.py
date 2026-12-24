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
FAST = [f"tests/test_{n}.py" for n in ("camera_hold", "balance_start", "realsensor", "sense_ball", "remote_sensor", "modegate", "modegate_reads", "hold_finish_thread", "trial_finish", "move_end_verdict", "watch_session_swap")]
EMU = ["tests/test_real_modes_emu.py", "tests/test_real_camera_fault_emu.py"]
MINE = ["tests/test_camera_edges.py", "tests/test_camera_life.py", "-k", os.environ.get("CRL_K", "not taken and not replaces")]
MUTANTS = [
    ("CONTROL", S, "", ""),
    # the fault and who is stopped for it
    ("a broken camera keeps a lingering look while a run holds it", S, "            self.unlinger()  # (a look that is over", "            self.runs or self.unlinger()  # (a look that is over"),
    ("a camera broken before its first frame is said opening", S, '        if self.fault is not None:\n            return "dead"\n        if self.held is not None and (phase := self.held.phase) != "live":\n            return phase', '        if self.held is not None and (phase := self.held.phase) != "live":\n            return phase\n        if self.fault is not None:\n            return "dead"'),
    ("the mode stopped for the camera goes to the zero pose", S, "        runner.host.mode = stop_mode(runner.host)\n", "        from host.session.host import Hold as H0\n        runner.host.mode = H0()\n"),
    ("a mode stopped for the camera is stopped only when nobody else holds it", S, "    if (why := sensor.fault) is not None and runner.host.mode is not None", "    if (why := sensor.fault) is not None and sensor.runs < 2 and runner.host.mode is not None"),
    ("a new connection's age is counted from the old one's last frame", S, "            self.last = self.clock()\n        sensor.acquire()", "        sensor.acquire()"),
    ("a new connection keeps the old one's still outlines", S, "            self.still = None  # a new subscription", "            pass  # a new subscription"),
    ("a run is not counted", S, "        self._count(1)\n", ""),
    ("the end of a run is not counted", S, "        if self.ended is not None:\n            self.ended()\n", ""),
    ("a hold can be let go twice", S, "            self.done = True\n        if self.ended", "        if self.ended"),
    ("a newer look leaves the older one's hold", S, "        timer.start()\n        self._end(old)", "        timer.start()"),
    ("the session's end leaves the look's hold", S, "    def close(self) -> None:\n        self.unlinger()\n", "    def close(self) -> None:\n"),
    ("the session's end leaves the connection", S, "        self.unlinger()\n        self.sensor.stop()", "        self.unlinger()"),
    ("the frames of a camera are read on after its fault", S, "            self.unlinger()  # (a look that is over keeps no broken subscription open: the next one opens anew)\n            return []", "            self.unlinger()"),
    # the subscription
    ("a holder's release closes it under the others", R, "            if self.wants:\n                return\n        self._drop()", "        self._drop()"),
    ("a closed connection's reader still speaks: the generation stands", R, "            self.gen += 1\n            sock, self.sock", "            sock, self.sock"),
    ("a closed connection's reader can fail the new one", R, "            if gen == self.gen and not self.stopped and self.error is None:", "            if not self.stopped and self.error is None:"),
    ("a closed connection's frames wait for the next holder", R, "            self.queue.clear()\n            self.anchor", "            self.anchor"),
    ("a new connection is live before its first frame", R, "self.sock, None, None, False\n", "self.sock, None, None, self.flowing\n"),
    ("a new connection is live before its first frame (at the connect)", R, 'sock, rd, ok["info"], False\n', 'sock, rd, ok["info"], self.flowing\n'),
    ("a new connection is live before its first frame (both)", R, ["self.sock, None, None, False\n", 'sock, rd, ok["info"], False\n'], ["self.sock, None, None, self.flowing\n", 'sock, rd, ok["info"], self.flowing\n']),
    ("an open nobody waits for any more stays", R, "            if self.stopped or self.wants == 0:", "            if self.stopped:"),
    ("an open that failed is never tried again", R, "        finally:\n            with self.lock:\n                self.opening = False", "        else:\n            with self.lock:\n                self.opening = False"),
    ("the next open says the last one's failure", R, "            self.opening, self.open_error = True, None", "            self.opening = True"),
    ("a stale frame of a closed connection is taken", R, "            if gen != self.gen:\n                return\n            if not self.flowing", "            if not self.flowing"),
    ("a later word replaces the first error", R, "not self.stopped and self.error is None:", "not self.stopped:"),
    ("a stopped sensor can be opened", R, "            self.stopped = True\n", ""),
    # the trial's end
    ("a trial's end leaves its hold on the camera", H, "        cam.release()  # (the camera's subscription", "        pass  # (the camera's subscription"),
    ("the watchdog finds the camera's loss and does nothing", H, "live.started_hold, m) or short\n", "live.started_hold, m)\n"),
    ("the loss of the camera ends the trial with no reason", H, "            live._finishing = None\n            live.hold(why)\n        elif (\n            lost and running", "            live._finishing = None\n            live.hold(None if why.startswith('the camera') else why)\n        elif (\n            lost and running"),
    ("the end for the camera keeps the balance's label", H, "            live._finishing = None\n            live.hold(why)\n        elif (\n            lost and running", "            live._finishing = None\n            live.hold(why, label=None)\n        elif (\n            lost and running"),
    ("the verdict does not say why the camera stopped", H, '    return f"the camera stopped: {camera.fault}"', '    return "the camera stopped"'),
    ("a trial of one that never opened is ended for a camera nobody lost", H, " or camera is None or camera.fault is None or", " or camera is None or (camera.fault is None and getattr(camera, 'state', '') != 'stale') or"),
    ("the trial installed does not take the camera's hold", M, "            live.trials.camera = (\n                hold", "            _ = (\n                hold"),
    ("a refused start leaves its hold", M, "                hold.release()\n            raise", "                pass\n            raise"),
    ("a trial that runs loses its camera when the start fails after it", M, "                hold is not None and live.trials.camera is not hold\n", "                hold is not None\n"),
    # what is said, and the look
    ("the readiness says live of a dead camera", G, '        camera="none" if sensor is None else sensor.state,', '        camera="none" if sensor is None else ("live" if sensor.state == "dead" else sensor.state),'),
    ("the readiness takes a dead camera for one that can be opened", G, 'snap.camera not in ("live", "idle", "opening")', 'snap.camera not in ("live", "idle", "opening", "dead")'),
    ("a refused look keeps its hold", B, "        hold.release()\n        return {\"why\": why}", "        return {\"why\": why}"),
    ("the report says idle always", P, '        "mode": s.mode,', '        "mode": "idle",'),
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
    mine = [MUTANTS[0], *MUTANTS[1:][i - 1 :: k]]
    with ThreadPoolExecutor(4) as ex:
        for line in ex.map(one, mine):
            print(line, flush=True)
