"""Shared parts of the link tests: a machine on the scripted G474, a wait, a stub pipe, a sender that plays the host's tick."""

import threading
import time

import numpy as np

from host.link import wire
from host.link.calmodel import IDENTITY
from host.base.linkvocab import LinkClosed
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.machine.realmachine import RealMachine
from tests.fake_g474 import FakeG474

IDENTITY_CRC = IDENTITY.config().crc


def make_fixture():
    """The body of the `make` fixture: `make(**kw)` is a scripted G474 (tests/fake_g474.py), closed when the test ends. A test file takes it with
    `make = pytest.fixture(make_fixture)` (the name is the fixture's)."""
    made = []

    def make(**kw):
        g = FakeG474(**kw)
        made.append(g)
        return g

    yield make
    for g in made:
        g.close()


def machine(fake, calib=IDENTITY, link_timeout=0.5, log=None, scale=1.0, **kw):
    """A RealMachine on the scripted G474. `scale`: link seconds per wall second (host/base/clock.py Clock): a test that waits for the G474's
    answer, not for a speed, runs it slow, so the link's own deadlines (REPLY_TIMEOUT, link_timeout) stretch by 1/scale and a loaded or paused
    computer (the lane's memory watchdog stops a job for 30 s and more) does not make a healthy G474 miss them (#378)."""
    clock = Clock(scale)
    return RealMachine(fake.connect, calib, clock, log or EventLog(clock=clock), link_timeout=link_timeout, **kw)


class Sender:
    """The host's tick: `machine.send(q)` every `period` s on its own thread, as realrun does."""

    def __init__(self, m, period=1 / 800, q=None):
        self.m, self.period, self.q = m, period, np.zeros(6) if q is None else q
        self.stop = threading.Event()
        self.errors = []
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        nxt = time.monotonic()
        while not self.stop.is_set():
            try:
                self.m.send(self.q, self.m.clock.now())
            except Exception as e:  # recorded for the test
                self.errors.append(e)
            nxt += self.period
            time.sleep(max(0.0, nxt - time.monotonic()))

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(2)


class StubPipe:
    """A Transport with no device: what was written, what the next reads give, and writes that fail or stall."""

    def __init__(self, reads=(), fail_writes=False, write_delay=0.0, partial=0):
        self.partial = partial  # the first write puts this many bytes in the pipe and then fails (a timed-out write)
        self.written: list[bytes] = []
        self.reads = list(reads)
        self.fail_writes, self.write_delay = fail_writes, write_delay
        self.closed = False

    def read(self, timeout):
        if self.reads:
            return self.reads.pop(0)
        time.sleep(min(timeout, 0.002))
        return b""

    def write(self, data):
        if self.write_delay:
            time.sleep(self.write_delay)
        if self.partial and not self.written:
            self.written.append(data[: self.partial])
            raise LinkClosed("stub: write timed out after a prefix")
        if self.fail_writes:
            raise LinkClosed("stub: write failed")
        self.written.append(data)

    def close(self):
        self.closed = True

    def sent(self):
        dec = wire.Decoder()
        return [m for blob in self.written for m in dec.feed(blob)]
