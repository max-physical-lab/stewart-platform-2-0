"""Shared parts of the link tests: a machine on the scripted G474, a wait, a stub pipe, a sender that plays the host's tick."""

import threading
import time

import numpy as np

from host.link import wire
from host.cal.calib import IDENTITY
from host.link.linkio import Clock, EventLog, LinkClosed
from host.served.realmachine import RealMachine

IDENTITY_CRC = IDENTITY.config().crc


def machine(fake, calib=IDENTITY, link_timeout=0.5, log=None, **kw):
    clock = Clock()
    return RealMachine(fake.connect, calib, clock, log or EventLog(clock=clock), link_timeout=link_timeout, **kw)


def until(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.002)
    return False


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
            self.written.append(data[:self.partial])
            raise LinkClosed("stub: write timed out after a prefix")
        if self.fail_writes:
            raise LinkClosed("stub: write failed")
        self.written.append(data)

    def close(self):
        self.closed = True

    def sent(self):
        dec = wire.Decoder()
        return [m for blob in self.written for m in dec.feed(blob)]
