"""A loaded computer holds the emulator (60–190 ms per step at load 80 on oscar, 11-30): neither side may read that as a deaf G474.

- the host (host/link/linkcore.py `check_heard`) times the applied-TARGET count's stall on the G474's clock (STATUS.now): STATUS sent late,
  each with the count as it was then, is no stall; a count that stands while the G474's own time runs is one;
- the emulator (host/emu/emulator.py `stamp`) stamps a TARGET at its tag (the host's link time on the shared clock) plus the wire's way,
  not when the held process read it: a burst read late is applied at the times it was written, never later than it was read.
"""

import math
from typing import Any
from collections import deque
from types import SimpleNamespace

import numpy as np

from host.link import wire
from host.link.calmodel import IDENTITY
from host.emu.emulator import USB_ONE_WAY, Emulator
from host.link.linkcore import DEAF_FRAMES, DEAF_STALL, LinkCore
from host.link.linkio import AHEAD


class Log:
    def __init__(self):
        self.ev = []

    def add(self, kind, **kw):
        self.ev.append(kind)


def core(sent, world=None) -> Any:
    """A LinkCore's deaf check alone: the TARGETs written at link times `sent`; `world` is what the clock publishes (a callable of
    the link time, or None: a real machine, every TARGET owed)."""
    clock: Any = SimpleNamespace(world_link=(lambda: None) if world is None else world)
    log: Any = Log()
    c: Any = LinkCore(lambda: (_ for _ in ()).throw(AssertionError("no pipe")), IDENTITY, clock, log, link_timeout=0.5)
    c.sent_times = deque(sent, maxlen=512)
    return c


def status(tgt, g474_now) -> Any:
    return SimpleNamespace(tgt=tgt, status=SimpleNamespace(now=g474_now, state="on"))


def test_status_that_arrives_late_with_the_count_of_its_own_time_is_no_stall():
    """The emulator held 150 ms: its STATUS reach us at link 0.15+, stamped 1 ms after the last change on its clock, the count as then."""
    sent = np.arange(0.0, 0.16, 1 / 800)  # the host wrote TARGETs all along
    c = core(sent)
    c.check_heard(status(10, 5.000), now=0.0)
    for k in range(4):
        c.check_heard(status(10, 5.001 + k * 0.00125), now=0.15 + k * 0.001)
    assert not c.deaf and c.trouble is None


def test_a_count_that_stands_on_the_g474s_own_clock_is_deaf():
    sent = np.arange(0.0, 0.2, 1 / 800)
    c = core(sent)
    c.check_heard(status(10, 5.000), now=0.0)
    t = 0.0
    while t < DEAF_STALL + 0.03:
        t += 0.00125
        c.check_heard(status(10, 5.000 + t), now=t)
    assert c.deaf and "applied none" in c.trouble and len(sent) > DEAF_FRAMES


def _overloaded(deaf: bool):
    """TARGETs written every 1.25 ms for 0.4 s while the emulator's world runs AHEAD behind the link (held all along). A deaf G474 applies none;
    a live one applies each TARGET its world has reached. Returns (core, deaf-at-end)."""
    sent = np.arange(0.0, 0.4, 1 / 800)
    world = [0.0]
    c = core(sent, world=lambda: world[0])
    tgt = 10
    for k in range(1, 320):
        t = k * 0.00125
        world[0] = (
            t - AHEAD
        )  # the cap holds link time AHEAD of the world: each TARGET is due once the world has reached it
        if not deaf:
            tgt = 10 + int(
                np.searchsorted(sent, world[0], side="right")
            )  # applied: the count of TARGETs the world has reached
        c.check_heard(status(tgt, t), now=t)
    return c


def test_an_overloaded_deaf_emulator_is_caught():
    c = _overloaded(deaf=True)
    assert c.deaf and "applied none" in c.trouble


def test_an_overloaded_live_emulator_is_not_read_as_deaf():
    c = _overloaded(deaf=False)
    assert not c.deaf and c.trouble is None


def emulator(base=10.0, c0=2.0, world_t=math.inf) -> Any:
    e: Any = object.__new__(Emulator)
    e.clock, e.base, e.c0, e._rx_last = SimpleNamespace(path="/shared"), base, c0, -math.inf
    e.board = SimpleNamespace(
        world=SimpleNamespace(p=SimpleNamespace(t=world_t))
    )  # (the world's now, plant s: ahead of every read by default)
    return e


def target(tag):
    return wire.encode(wire.Target(tag, np.zeros(6)))[:-1]  # (the COBS body: the bytes before its 0x00)


def test_a_target_read_late_is_stamped_when_it_was_written():
    e = emulator()
    # written at link 2.000, 2.00125, 2.0025; the held process read all three at plant 10.150
    ats = [e.stamp(target(2.0 + k * 0.00125), got=10.150) for k in range(3)]
    np.testing.assert_allclose(ats, [10.0 + k * 0.00125 + USB_ONE_WAY for k in range(3)], atol=2e-6)


def test_a_stamp_is_never_later_than_the_read_nor_before_the_last():
    e = emulator()
    assert e.stamp(target(2.5), got=10.2) == 10.2  # (a tag ahead of the read: the read bounds it)
    assert e.stamp(target(2.0), got=10.3) == 10.2  # (never before the last packet's)
    assert e.stamp(b"\x01\x02", got=10.4) == 10.4  # (not a TARGET: when it was read)


def test_an_aux_read_by_a_world_behind_the_line_does_not_hold_back_the_targets_after_it():
    """#376: an `esp` command (AUX) read at plant 11.000 while the world was at 10.991 was stamped 11.000; the inbox is applied in order, so
    the TARGETs due after it waited for the world to reach 11.000, their count stood and the host read a deaf G474 (SIM 3/10 sends, 12-05).
    Stamped at the world's now, the TARGETs keep their own times."""
    e = emulator(world_t=10.991)
    aux = wire.encode(wire.AuxCmd(1, "imu id"))[:-1]
    ats = [
        e.stamp(target(2.990), got=11.0),
        e.stamp(aux, got=11.0),
        e.stamp(target(2.995), got=11.0),
        e.stamp(target(2.999), got=11.0),
    ]
    np.testing.assert_allclose(
        ats, [10.990 + USB_ONE_WAY, 10.991, 10.995 + USB_ONE_WAY, 10.999 + USB_ONE_WAY], atol=2e-6
    )


def test_without_a_shared_clock_the_read_is_the_stamp():
    e = emulator()
    e.clock = SimpleNamespace(path=None)
    assert e.stamp(target(2.0), got=10.15) == 10.15


def test_stale_status_read_after_a_reconnect_is_not_deaf_and_a_deaf_g474_still_is():
    """felix 12-04 (#315): a hub starting on a loaded computer read STATUS up to 2.3 s old after a reconnect; those were made before its
    TARGETs went out, so their count stood still. Judged by when they were read that was a deaf G474 (a loss, a reconnect, the next
    one); judged by when they were made (the least arrival − G474 time) it is not. Then the reader catches up and the count stands: deaf."""
    c = core([])
    for k in range(40):  # the first connection: fresh STATUS, link time = G474 time − 7 s
        c.check_heard(status(100, 7.0 + k * 0.00125), now=k * 0.00125)
    c.tgt_last, c.tgt_changed = -1, 10.0  # a reconnect at link 10 (LinkCore._begin_connection)
    c.sent_times.extend(np.arange(12.0, 13.0, 1 / 800))  # TARGETs from link 12 on
    for k in range(400):  # read at 12.5 s on, made 2.3 s earlier: before any TARGET of this connection
        c.check_heard(status(100, 7.0 + 10.2 + k * 0.00125), now=12.5 + k * 0.00125)
    assert not c.deaf and c.trouble is None
    for k in range(80):  # caught up: fresh STATUS, made after the TARGETs, the count still standing
        c.check_heard(status(100, 7.0 + 13.0 + k * 0.00125), now=13.0 + k * 0.00125)
    assert c.deaf and "applied none" in c.trouble


def test_a_delay_bursts_old_targets_are_no_ones_the_g474_should_have_counted():
    """12-14 REAL, link inject delay 0.6 s on the #1116 firmware: the G474 drops the burst's TARGETs older than its silence budget and counts none, and 9 ms in the host called
    that deaf (#1202). A TARGET written already older than FW_SILENCE_S is not owed; fresh ones the G474 applies none of still are."""
    c, q = core([]), np.zeros(6)
    for k in range(52):  # the burst's first frames: made 0.6 s ago, written 0.2 ms apart
        c.target_sent(10.0 + k * 0.0002, wire.Target(9.4 + k * 0.00125, q))
    assert len(c.sent_times) == 0 and c.stats["sent"] == 52
    c.check_heard(status(10, 5.000), now=10.0)
    for k in range(1, 40):  # a stall over the stale ones: no one is owed
        c.check_heard(status(10, 5.000 + k * 0.00125), now=10.0 + k * 0.00125)
    assert not c.deaf and c.trouble is None
    for k in range(40):  # then the host's own, fresh ones, none applied
        c.target_sent(10.1 + k * 0.00125, wire.Target(10.1 + k * 0.00125 - 0.002, q))
    for k in range(1, 40):
        c.check_heard(status(10, 5.2 + k * 0.00125), now=10.2 + k * 0.00125)
    assert c.deaf
