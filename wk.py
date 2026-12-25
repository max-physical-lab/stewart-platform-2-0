"""The balance loop between the camera's process and the board, in real time, one change at a time: how old is the picture behind what the board is told?

    uv run --frozen python -B wk.py OUT.npz [--variants timer,wake,...] [--secs 20] [--work 1.2] [--order N]

The real hub loop (RtRunner, RtMachine) and the real daemon; a stand-in for the board in a process of its own, which notes when each TARGET comes in and with what
crank angles; a stand-in for camd in another, which writes 120 stamps a second down a pipe, each 24.7 ms after its exposure (REAL, 12-25). The mode answers
A sin(w * e) of roll, e the exposure of the newest picture the hub holds, so the phase of what comes in at the board is the whole delay, exposure -> crank command, and nothing of
a law or a ball is in it. No plant is simulated, so it runs at the clock's own rate on a small computer, which the emulated machine does not.

VARIANT:
  timer      the loop's pass comes 5 ms after the last one: the sensor says nothing of its frames (the program before #2041)
  wake       the sensor says when a frame can be taken: the program
  oldpic10   control: `wake`, and each picture comes in 10 ms later
The loop, the lock and the socket are the program's; nothing of it is replaced.
`--amp DEG`: the swing's A (2 swings a second).
`--work MS`: that much computing in each pass (the law, the filter, the frames), as measured on the emulated hub; it holds Python's lock as they do.
Nothing of the program is edited: the variants replace functions in this process."""

from __future__ import annotations

import argparse
import json
import math
import os
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections import deque, namedtuple
from pathlib import Path

import numpy as np

sys.path.insert(0, os.getcwd())
HZ, FPS, CAM_S = 2.0, 120.0, 0.0247
W = 2 * math.pi * HZ
KNOWN = {"timer", "wake", "oldpic10"}
Frame = namedtuple("Frame", "t ready")  # when it was exposed, when the hub had it
KEYS = ("start", "sent", "exp", "arr", "told")
now = time.monotonic


def board(out: str) -> None:
    from core.rig import rig_of
    from host.link import wire
    from host.link.calmodel import IDENTITY
    from kin.crank import CrankIK
    from tests.test_rtclient_e2e import FakeG474Pty

    got: list[tuple] = []

    class Noting(FakeG474Pty):
        def handle_msg(self, msg):
            if isinstance(msg, wire.Target):
                got.append((now(), msg.tag, *msg.q))
            super().handle_msg(msg)

    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    b = Noting(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma), health=True)
    end = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: end.set())
    print(b.slave_path, flush=True)
    parent = os.getppid()
    while not end.wait(1.0) and os.getppid() == parent:  # (a run that died leaves nothing behind)
        pass
    assert b.error is None, b.error
    np.save(out, np.array(got))
    b.close()


def camera(fd: int, late: float) -> None:
    t = now() + 0.5
    while True:
        t += 1 / FPS
        while (left := t + late - now()) > 0:
            time.sleep(left)
        try:
            os.write(fd, struct.pack("<d", t - CAM_S))
        except BrokenPipeError:
            return


def dist(name, x):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if not len(x):
        return f"  {name:42s} n=0"
    p = lambda q: float(np.percentile(x, q))
    return f"  {name:42s} n={len(x):6d} min {x.min():6.2f} median {p(50):6.2f} mean {x.mean():6.2f} p90 {p(90):6.2f} " + (f"p99 {p(99):6.2f}" if len(x) >= 1000 else "p99 (n<1000)") + f" max {x.max():7.2f}"


def delay_of(t, y):
    """(delay ms, amplitude) of y(t) = a + b sin(W (t - d)); either sign of b."""
    X = np.c_[np.sin(W * t), np.cos(W * t), np.ones(len(t)), t - t.mean()]
    s, c = np.linalg.lstsq(X, y, rcond=None)[0][:2]
    return (math.atan2(-c, s) / W) % (math.pi / W) * 1e3, math.hypot(s, c)


def one(name: str, secs: float, work: float, amp: float) -> dict:
    v = set(name.split("+"))
    assert v <= KNOWN, v
    d = Path(tempfile.mkdtemp(prefix="sp2-hc-"))
    os.environ["SP2_STATE_DIR"] = str(d)
    from core import threadqos

    threadqos.install("real")  # (the REAL hub's class for every thread; nothing on Linux)
    from core.rig import rig_of
    from host.base.clock import Clock, shared_clock
    from host.base.eventlog import EventLog
    from host.link import wire
    from host.link.calmodel import IDENTITY
    from host.rtclient.machine import RtMachine
    from host.served import rtrun
    from host.served.realsensor import RealSensor
    from host.session.host import Host
    from kin.lash import LashIK
    from tests.rtstub import sp2_daemon_binary
    from tests.test_rtclient_e2e import named, wait_until

    class Sensor:
        fault = told = None
        state = "live"

        def __init__(self, fd):
            self.fd, self.q, self.lock, self.came, self.held = fd, deque(maxlen=64), threading.Lock(), threading.Event(), self
            threading.Thread(target=self.run, name="remote-sensor", daemon=True).start()

        def run(self):
            while len(b := os.read(self.fd, 8)) == 8:
                with self.lock:
                    self.q.append(Frame(struct.unpack("<d", b)[0], now()))
                    self.came.set()

        def poll(self):
            P.clear()
            P["start"] = now()
            with self.lock:
                out = list(self.q)
                self.q.clear()
                self.came.clear()
            return out

        def wait_frame(self, timeout):
            return "timer" not in v and RealSensor.wait_frame(self, timeout)

        def look(self, *_):
            pass

        def unlinger(self):
            pass

    class Echo:
        label, newest = "idle", Frame(math.nan, math.nan)

        def frame(self, f, _host):
            self.newest = f

        def pose(self, _t, _host):
            end = now() + work / 1e3
            while now() < end:
                pass
            e = self.newest[0]
            y = amp * math.sin(W * e) if math.isfinite(e) else 0.0
            P["exp"], P["arr"], P["told"] = *self.newest, y
            return np.array([0, 0, 0, y, 0, 0])

    P: dict = {}
    rows: list[tuple] = []
    ticks: list[tuple] = []
    pairs: list[tuple] = []
    env = {**os.environ, "PYTHONPATH": os.getcwd()}
    b = subprocess.Popen([sys.executable, "-B", __file__, "board", str(d / "board.npy")], stdout=subprocess.PIPE, text=True, env=env)
    path = b.stdout.readline().strip()
    rd, wr = os.pipe()
    cam = subprocess.Popen([sys.executable, "-B", __file__, "camera", str(wr), "0.010" if "oldpic10" in v else "0"], pass_fds=(wr,), env=env)
    os.close(wr)
    clock = Clock(1.0, shared_clock())
    log = EventLog(d / "link.jsonl", clock, raw=True, raw_by_daemon=True)
    binary = sp2_daemon_binary()
    m = RtMachine(path, IDENTITY, named(binary), rate_hz=800.0, link_timeout=0.3, clock=clock, log=log).open()
    run = rtrun.RtRunner(Host(rig_of(), 800.0), m, clock, rate=800.0, log=log, sensor=Sensor(rd))
    run.start()
    assert wait_until(lambda: m.qok == wire.QOK_ALL, 10.0)
    with run.lock:
        m.power("enable")
    assert wait_until(lambda: m.status().state == "on", 10.0)
    run.host.lash = LashIK(run.host.ik, 1e-3 * np.radians([1.0, 1.5, 1.4, 1.0, 2.0, 1.8]))
    send = m.client.send_pose_target

    def sent(pose, ttl):
        send(pose, ttl)
        P["sent"] = now()
        rows.append(tuple(P.get(k, math.nan) for k in KEYS))

    m.client.send_pose_target = sent
    tap = m.on_tape_cb

    def tape(samples):
        tap(samples)
        ticks.extend((m.host_time(x.link_s), x.aim_age_ms, x.pose[3]) for x in samples)

    m.on_tape_cb = tape
    done = threading.Event()

    def sample():
        while not done.wait(0.01):
            m0 = now()
            lk = clock.now()
            pairs.append(((m0 + now()) / 2, lk))

    threading.Thread(target=sample, daemon=True).start()
    echo = Echo()
    ready = run.orders.ready(echo)
    with run.lock:
        run.orders.install(ready, lambda: None)
    time.sleep(2.0)
    t0 = now()
    time.sleep(secs)
    t1 = now()
    state, mode = m.status().state, type(run.host.mode).__name__
    done.set()
    with run.lock:
        run.orders.hold()
    time.sleep(0.1)
    m.power("stop")
    cam.terminate(), cam.wait(5)
    run.stop()
    m.close()
    b.send_signal(signal.SIGTERM), b.wait(10)
    got = np.load(d / "board.npy")
    r = np.array(rows, float)
    r = r[(r[:, 0] > t0) & (r[:, 0] < t1)]
    c = {k: r[:, i] for i, k in enumerate(KEYS)}
    mm, lk = np.array(pairs).T
    tk = np.array(ticks, float)
    tw = np.interp(tk[:, 0], np.maximum.accumulate(lk), mm)
    age = tk[:, 1]
    since = tw - age / 1e3  # when the command each tick follows was taken: it stands still while no newer one comes
    since = since[np.isfinite(since)]
    adopt = since[np.r_[True, np.diff(since) > 6e-4]]
    i = np.searchsorted(adopt, c["sent"] - 3e-4)
    taken = np.where(i < len(adopt), adopt[np.minimum(i, len(adopt) - 1)], np.nan)
    ms = lambda x: np.asarray(x) * 1e3
    first = np.r_[True, np.diff(c["exp"]) > 0]
    split = {
        "picture: exposure -> hub": ms(c["arr"] - c["exp"])[first],
        "at the hub -> the pass takes it": ms(c["start"] - c["arr"])[first],
        "the pass, to the written target": ms(c["sent"] - c["start"]),
        "written -> taken by a tick": ms(taken - c["sent"]),
        "pass to pass": ms(np.diff(c["start"])),
        "picture at the hub -> taken by a tick": ms(taken - c["arr"])[first],
        "exposure -> taken by a tick": ms(taken - c["exp"])[first],
    }
    on = (got[:, 0] > t0) & (got[:, 0] < t1)
    at, q = got[on, 0], got[on, 2:8]
    legs = [delay_of(at, q[:, k]) for k in range(6)]
    best = sorted(legs, key=lambda x: -x[1])[:4]
    crank = float(np.mean([x[0] for x in best]))
    told = delay_of(c["sent"], c["told"])[0]
    ok = (tw > t0) & (tw < t1)
    pose = delay_of(tw[ok], tk[ok, 2])
    print(f"== {name}  passes {len(r)}  targets at the board {len(at)}, longest gap {np.diff(at).max() * 1e3:.1f} ms  state {state} mode {mode}  amp {amp:g}  load {os.getloadavg()[0]:.1f}")
    for k, x in split.items():
        print(dist(k, x))
    print(f"  the swing, from the exposure: at the hub's sending {told:.2f}, the engine's pose {pose[0]:.2f} (roll {pose[1]:.3f} deg), crank command as the board gets it {crank:.2f} ms (legs {max(x[0] for x in best) - min(x[0] for x in best):.2f} apart)", flush=True)
    return {**{k.replace(" ", "_").replace(":", "").replace("->", "to"): x for k, x in split.items()}, "swing": np.array([told, pose[0], crank])}


def main() -> None:
    if sys.argv[1] == "board":
        return board(sys.argv[2])
    if sys.argv[1] == "camera":
        return camera(int(sys.argv[2]), float(sys.argv[3]))
    ap = argparse.ArgumentParser()
    ap.add_argument("out"), ap.add_argument("--variants", default="timer"), ap.add_argument("--secs", type=float, default=20.0)
    ap.add_argument("--work", type=float, default=1.2), ap.add_argument("--order", type=int, default=0), ap.add_argument("--one", action="store_true"), ap.add_argument("--amp", type=float, default=1.5)
    a = ap.parse_args()
    names = a.variants.split(",")
    if a.one:
        try:
            np.savez_compressed(a.out, **one(names[0], a.secs, a.work, a.amp))
        except BaseException:  # noqa: BLE001 (the hub's own threads would keep a failed run alive)
            traceback.print_exc()
            sys.stderr.flush(), os._exit(1)
        return
    names = names[a.order % len(names) :] + names[: a.order % len(names)]  # (each repeat begins elsewhere: a drift of the computer does not stay with one)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    table: dict[str, list] = {}  # variant -> each of its goes, in the order they ran: [at the hub's sending, the engine's pose, the crank command], ms
    for i, x in enumerate(names):
        f = f"{a.out}.{i}.{x}.npz"
        rc = subprocess.run([sys.executable, "-B", __file__, f, "--one", "--variants", x, "--secs", str(a.secs), "--work", str(a.work), "--amp", str(a.amp)], stderr=subprocess.STDOUT).returncode
        table.setdefault(x, []).append(np.load(f)["swing"].tolist() if rc == 0 else None)
    print("SWING", json.dumps(table))


if __name__ == "__main__":
    main()
