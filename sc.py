"""How long a Stop takes from the hub's call to the board, in real time, beside each kind of load.

    uv run --frozen python -B stopchain2.py OUT.npz [--n 20] [--states idle,stream,...] [--late MS]

The real RtMachine, RtRunner and daemon; a stand-in for the board in a process of its own, which notes when the POWER stop comes in. All times are this computer's
one monotonic clock. The page's way to the hub (about a millisecond) is not in it (emu_stop.py), nor how long an axis takes to come to rest.

STATE:  idle        on, holding
        stream      a pose stream, 200 a second
        trajectory  a trajectory of 2 s, somewhere in its middle
        upload      while the longest trajectory (15,001 poses) is packed, written, read and checked, at a random moment of its first 0.1 s
        deaf        the hub's reader of the daemon's telemetry has stood still for 3 s, in a pose stream (the Stop's own answer comes by it too)
`--late MS`: control, that much sleep before the Stop asks for the sending lock: the sums must show it."""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

import numpy as np

sys.path.insert(0, os.getcwd())
STATES = "idle,stream,trajectory,upload,deaf"
now = time.monotonic


def board(out: str) -> None:
    from core.rig import rig_of
    from host.link import wire
    from host.link.calmodel import IDENTITY
    from kin.crank import CrankIK
    from tests.test_rtclient_e2e import FakeG474Pty

    stops, targets = [], []

    class Noting(FakeG474Pty):
        def handle_msg(self, msg):
            if isinstance(msg, wire.PowerCmd) and msg.action == "stop":
                stops.append(now())
            elif isinstance(msg, wire.Target):
                targets.append(now())
            super().handle_msg(msg)

    b = Noting(CrankIK(rig_of()).solve(np.zeros(6)), wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma), health=True)
    end = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: end.set())
    print(b.slave_path, flush=True)
    parent = os.getppid()
    while not end.wait(1.0) and os.getppid() == parent:  # (a run that died leaves nothing behind)
        pass
    assert b.error is None, b.error
    np.savez(out, stops=np.array(stops), targets=np.array(targets))
    b.close()


def dist(name, x):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if not len(x):
        return f"  {name:46s} n=0"
    return f"  {name:46s} n={len(x):3d} min {x.min():7.2f} median {np.median(x):7.2f} mean {x.mean():7.2f} p90 {np.percentile(x, 90):7.2f} max {x.max():7.2f}"


def main() -> None:
    if sys.argv[1] == "board":
        return board(sys.argv[2])
    ap = argparse.ArgumentParser()
    ap.add_argument("out"), ap.add_argument("--n", type=int, default=20), ap.add_argument("--states", default=STATES), ap.add_argument("--late", type=float, default=0.0)
    a = ap.parse_args()
    d = Path(tempfile.mkdtemp(prefix="sp2-sc-"))
    os.environ["SP2_STATE_DIR"] = str(d)
    from core import threadqos

    threadqos.install("real")
    from core.rig import rig_of
    from host.base.clock import Clock, shared_clock
    from host.base.eventlog import EventLog
    from host.base.linkvocab import LinkError
    from host.link import wire
    from host.link.calmodel import IDENTITY
    from host.rtclient.machine import RtMachine
    from host.served.rtrun import RtRunner
    from host.session.basicmodes import Follow
    from host.session.host import Host
    from tests.rtstub import sp2_daemon_binary
    from tests.test_rtclient_e2e import named, wait_until

    b = subprocess.Popen([sys.executable, "-B", __file__, "board", str(d / "board.npz")], stdout=subprocess.PIPE, text=True, env={**os.environ, "PYTHONPATH": os.getcwd()})
    path = b.stdout.readline().strip()
    clock = Clock(1.0, shared_clock())
    log = EventLog(d / "link.jsonl", clock, raw=True, raw_by_daemon=True)
    m = RtMachine(path, IDENTITY, named(sp2_daemon_binary()), rate_hz=800.0, link_timeout=0.3, clock=clock, log=log).open()
    run = RtRunner(Host(rig_of(), 800.0), m, clock, rate=800.0, log=log)
    run.start()
    assert wait_until(lambda: m.qok == wire.QOK_ALL, 10.0)
    mine = threading.local()
    mark: dict[str, float] = {}

    class TimedLock:
        def __init__(self, inner):
            self.inner = inner

        def __enter__(self):
            who = getattr(mine, "who", None)
            if who == "stop" and a.late:
                time.sleep(a.late / 1e3)
            t = now()
            self.inner.acquire()
            if who:
                mark.setdefault(who + " asked", t), mark.setdefault(who + " had", now())

        def __exit__(self, *e):
            if who := getattr(mine, "who", None):
                mark.setdefault(who + " written", now())
            self.inner.release()

    m.client._tx_lock = TimedLock(m.client._tx_lock)
    deaf = threading.Event()
    tap = m.on_tape_cb

    def tape(samples):
        while deaf.is_set():
            time.sleep(0.005)
        tap(samples)

    m.on_tape_cb = tape
    wave = lambda u: np.array([0, 0, 2 * math.sin(2 * math.pi * 0.5 * u), 0, 0, 0])
    rnd, tid = random.Random(1), 1000

    def path(n):  # from where the plate stands, some way towards level and back every 2 s, starting at rest; every axis moves, so each number is written out whole
        at = np.asarray(run.host.setpoint, float)
        to = np.where(at > 0, -1.0, 1.0) * [0.7, 0.6, 2.0, 0.5, 0.4, 0.3]
        return [(at + to * 0.5 * (1 - math.cos(math.pi * k * 0.00125))).tolist() for k in range(n)]

    print(f"the longest trajectory: {len(json.dumps(path(15001))) / 1e6:.2f} MB of poses")
    from host.rtclient import conn, protocol as proto

    long, pack, whole, last = path(15001), [], [], []
    for _ in range(20):
        t = now()
        proto.pack_json_cmd({"cmd": "load_trajectory", "id": 1, "traj_id": 1, "dt": 0.00125, "first": 0, "of": 15001, "poses": [list(map(float, x)) for x in long[: conn.PIECE]], "recovery": False})
        pack.append(now() - t)
    rpc, took = m.client.rpc, []

    def timed(cmd, params=None, timeout_s=2.0):
        t = now()
        try:
            return rpc(cmd, params, timeout_s)
        finally:
            took.append(now() - t)

    with run.lock:
        m.power("enable")
    assert wait_until(lambda: m.status().state == "on", 5.0), m.status()
    time.sleep(0.15)
    m.client.rpc = timed
    for k in range(20):
        took.clear()
        t = now()
        m.client.load_trajectory(10 + k, 0.00125, long)
        whole.append(now() - t), last.append(took[-1])
        pieces = took[:-1]
    m.client.rpc = rpc
    m.power("stop")
    assert wait_until(lambda: m.status().state == "stopped", 5.0), m.status()
    print(f"pieces of {conn.PIECE} poses")
    for name, x in (("one piece packed", pack), ("one piece, sent and answered (packing in it)", pieces), ("the last piece: the whole path's check in it", last), ("the whole path, 15,001 poses", whole)):
        print(dist(name, np.array(x) * 1e3))
    results: dict[str, list[dict]] = {}
    for state in a.states.split(","):
        for _ in range(a.n):
            with run.lock:
                m.power("enable")
            assert wait_until(lambda: m.status().state == "on", 5.0), m.status()
            time.sleep(0.15)
            mark.clear()
            load = None
            if state in ("stream", "deaf"):
                start = Follow(wave)
                ready = run.orders.ready(start)
                with run.lock:
                    run.orders.install(ready, lambda: None)
                time.sleep(0.3 + rnd.uniform(0, 0.05))
                if state == "deaf":
                    deaf.set()
                    time.sleep(3.0)
            elif state == "trajectory":
                tid += 1
                m.client.load_trajectory(tid, 0.00125, path(1600))  # (without the runner: no mode of the host's is in the way of the Stop)
                m.client.rpc("start_trajectory", {"traj_id": tid})
                time.sleep(rnd.uniform(0.3, 1.5))
            elif state == "upload":
                tid += 1
                long = path(15001)

                def put(i=tid, long=long):
                    mine.who = "load"
                    mark["load"] = now()
                    try:
                        m.client.load_trajectory(i, 0.00125, long)
                    except Exception as e:  # noqa: BLE001 a refused or cut load is a result here
                        mark["load failed"] = 1.0
                        print("  load:", type(e).__name__, str(e)[:120])
                    mark["loaded"] = now()

                load = threading.Thread(target=put)
                due = now() + rnd.uniform(0.0, 0.1)
                load.start()
                time.sleep(max(0.0, due - now()))
            else:
                time.sleep(rnd.uniform(0, 0.02))
            mine.who = "stop"
            mark["due"] = mark["pressed"] = now()
            if state == "upload":
                mark["due"] = due
            try:
                m.power("stop")
                mark["answered"] = now()
            except LinkError:  # (the answer comes by the reader that stands still: its 2 s are up. The Stop itself is judged at the board)
                assert state == "deaf"
                mark["unanswered"] = 1.0
            finally:
                mine.who = None
            deaf.clear()
            if load is not None:
                load.join()
            with run.lock:
                run.orders.hold()
            assert wait_until(lambda: m.status().state == "stopped", 5.0), m.status()
            results.setdefault(state, []).append(dict(mark))
            time.sleep(0.1)
    stats = {k: v for k, v in m.stats.items() if "drop" in k}
    run.stop()
    m.close()
    b.send_signal(signal.SIGTERM), b.wait(10)
    stops = np.load(d / "board.npz")["stops"]
    save = {}
    print(f"load {os.getloadavg()[0]:.1f}; dropped at the end {stats}{f'; late {a.late:g} ms' if a.late else ''}")
    for state, rs in results.items():
        g = lambda k: np.array([r.get(k, math.nan) for r in rs])
        at = np.array([stops[stops >= r["pressed"]][0] if (stops >= r["pressed"]).any() else math.nan for r in rs])
        out = {
            "due -> this thread runs (Python's lock)": g("pressed") - g("due"),
            "pressed -> asks for the sending lock": g("stop asked") - g("pressed"),
            "waiting for the sending lock": g("stop had") - g("stop asked"),
            "written -> the board has it": at - g("stop written"),
            "pressed -> the board has it": at - g("pressed"),
            "due -> the board has it": at - g("due"),
            "pressed -> the hub has the answer": g("answered") - g("pressed"),
        }
        if state == "upload":
            total, during = out["due -> the board has it"], g("due") < g("loaded")
            out |= {"load: begun -> answered or refused": g("loaded") - g("load"), "  of them due before the load's end": total[during], "  of them due after it": total[~during]}
        print(f"== {state}: {len(rs)} Stops, {int(np.isfinite(at).sum())} came in at the board, {int(np.nansum(g("unanswered")))} without an answer in 2 s")
        for k, x in out.items():
            print(dist(k, x * 1e3))
            save[f"{state}_{k.strip()}".replace(" ", "_").replace(":", "").replace("->", "to")] = x * 1e3
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(a.out, **save)
    sys.stdout.flush()


if __name__ == "__main__":
    try:
        main()
    except BaseException:  # noqa: BLE001 (the hub's own threads would keep a failed run alive)
        traceback.print_exc()
        sys.stdout.flush(), sys.stderr.flush(), os._exit(1)
    os._exit(0) if len(sys.argv) > 1 and sys.argv[1] != "board" else None
