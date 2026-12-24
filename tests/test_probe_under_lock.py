"""Probe, not for main: on the emulated hub, what files and sockets are opened while the runner's lock is owned, and how long each holder keeps it."""

from __future__ import annotations

import sys
import threading
import time

import pytest

from host.base.refused import Refused
from host.session.host import Hold
from tests import built
from tests.realws import emu_server, run, until
from tests.test_real_client import off_loop

try:
    from tests.test_run_replaced_emu import _leader, _trial
except ImportError:  # (the old code's tree)
    from tests.probe_emu_support import _leader, _trial

EVENTS = {"open", "socket.connect", "socket.getaddrinfo", "subprocess.Popen", "os.rename", "os.mkdir", "os.remove"}


def _who(frame, n=8):
    out = []
    while frame is not None and len(out) < n:
        f = frame.f_code
        if ("/host/" in f.co_filename or "/core/" in f.co_filename) and "/tests/" not in f.co_filename:
            out.append(f"{f.co_filename.rsplit('/', 1)[-1]}:{frame.f_lineno}:{f.co_name}")
        frame = frame.f_back
    return " < ".join(out)


class Timed:
    def __init__(self, held):
        self.lock, self.held, self.depth, self.t0 = threading.RLock(), held, 0, 0.0

    def acquire(self, blocking=True, timeout=-1):
        got = self.lock.acquire(blocking, timeout)
        if got:
            self.depth += 1
            if self.depth == 1:
                self.t0 = time.perf_counter()
        return got

    def release(self):
        self.depth -= 1
        if self.depth == 0 and (ms := (time.perf_counter() - self.t0) * 1e3) > 2.0:
            who = _who(sys._getframe(1), 3)
            self.held.setdefault(who, []).append(ms)
        self.lock.release()

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *a):
        self.release()

    def _is_owned(self):
        return self.lock._is_owned()


@pytest.fixture(autouse=True)
def _own_state(monkeypatch, tmp_path):
    built.ball_lag_path()
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))


def test_under_the_lock():
    seen: dict = {}
    held: dict = {}
    box: list = []

    def hook(event, args):
        if box and event in EVENTS and box[0]._is_owned():
            key = f"{event} {str(args[0])[-50:]} | {_who(sys._getframe(1))}"
            seen[key] = seen.get(key, 0) + 1

    sys.addaudithook(hook)

    async def go():
        async with emu_server(booted=True) as (c, _, live):
            cl = await _leader(c, live)
            r = live.session.runner
            old = r.lock
            with old:
                r.lock = Timed(held)
            box.append(r.lock)
            await _trial(cl, live, "one")
            try:
                await _trial(cl, live, "two")
                print("\n== a second recorded trial: accepted")
            except Refused as e:
                print(f"\n== a second recorded trial: refused: {e}")
            home = live.session.ready()[0].home.tolist()
            await off_loop(cl.command, {"type": "move", "target": home, "legs": None})
            await until(lambda: isinstance(live.session.host.mode, Hold), 60)
            try:
                await _trial(cl, live, "three")
            except Refused as e:
                print(f"== a recorded trial after the move: refused: {e}")
            await off_loop(live.end.shutdown)
            box.clear()
            await off_loop(cl.close)

    run(go(), 900)
    print("== opened under the runner's lock:")
    for k, n in sorted(seen.items(), key=lambda kv: -kv[1]):
        print(n, k)
    print("== held over 2 ms (times, longest ms, by whom):")
    for k, v in sorted(held.items(), key=lambda kv: -max(kv[1])):
        print(len(v), round(max(v), 1), k)
