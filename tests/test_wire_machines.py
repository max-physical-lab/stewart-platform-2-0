"""The wire of every machine against its own core: what Python encodes the C deframer reads field for field, and what the C encoder sends
Python reads and writes back byte for byte. The machine definition the codec is shaped by (hwc/motor/fwcfg.py) is the one the core was built with."""

import ctypes as C

import numpy as np
import pytest

from host.base import machines
from hwc.motor.fwcfg import machine
from host.emu import applib as A
from host.emu.corebuild import build_of
from hwc.motor.emu import app, lib
from hwc.motor import wire

MACHINES = ("stewart", "two_axis")


@pytest.mark.parametrize("name", MACHINES)
def test_the_definition_is_the_built_cores(name):
    m, built = machine(machines.header(name)), lib.machine(build_of(name))
    assert (m.n, m.per_bus, m.ratio) == (built.n, built.per_bus, built.ratio)


@pytest.mark.parametrize("name", MACHINES)
def test_what_the_host_sends_the_core_reads(name):
    m = machine(machines.header(name))
    core, msg = app.codec(build_of(name)), app.msg_type(m.n)
    q = [0.125 * (i + 1) for i in range(m.n)]
    wiring = (
        tuple(range(1, m.n + 1)),
        (-1, 1) * (m.n // 2),
        tuple(range(m.n)),
        tuple(1000 + i for i in range(m.n)),
    )
    sent = [
        wire.Target(1.5, np.array(q)),
        wire.PowerCmd(2, "reboot", m.n - 1),
        wire.ConfigCmd(3, *wiring, q_ref=(*q[:-1], None)),
        wire.OriginCmd(4, tuple(range(-1, m.n - 1))),
    ]
    stream = b"".join(wire.encode(s, m) for s in sent)
    got, frames, bad = (msg * 8)(), C.c_uint32(), C.c_uint32()
    assert core.sw_decode(stream, len(stream), got, 8, C.byref(frames), C.byref(bad)) == 4 and bad.value == 0
    target, power, config, origin = got[:4]
    assert list(target.q) == q and target.tag_us == 1_500_000
    assert (power.seq, power.leg) == (2, m.n - 1)
    assert (tuple(config.addr), tuple(config.sign), tuple(config.turns), tuple(config.current)) == wiring
    assert config.ref_mask == (1 << (m.n - 1)) - 1 and list(config.q_ref)[:-1] == q[:-1]
    assert tuple(origin.turns) == sent[3].turns


@pytest.mark.parametrize("name", MACHINES)
def test_what_the_core_sends_the_host_reads_and_writes_back(name):
    m = machine(machines.header(name))
    ints = lambda start: tuple(range(start, start + m.n))
    status = wire.Status(
        np.arange(m.n, dtype=float),
        np.arange(m.n) / 8,
        "on",
        ("on",) * (m.n - 1) + ("tripped",),
        None,
        True,
        2.0,
        0.5,
        (m.n - 1,),
    )
    raw = A.status_bytes(7, status, 11, 12, 13, 14, (1 << m.n) - 1, m=m)
    got = wire.decode(raw[:-1], m)
    assert np.array_equal(got.status.q, status.q) and np.array_equal(got.status.t, status.t)
    assert (got.status.drives, got.status.back, got.qok) == (status.drives, status.back, (1 << m.n) - 1)
    assert wire.encode(got, m) == raw

    health = wire.HealthMsg(
        1, 2, 3, 4, 5, 6, (7,) * m.buses, (8,) * m.buses,
        ints(10), ints(20), ints(30), ints(40), ints(50),
        1, 99, ints(-1), 60,
        tuple(range(7)) if m.esp else None,
        wire.FanState(1, 2, 3, True, 0) if m.fan else None,
        wire.MpwrState(True, 5, 0, 0),
        (None,) * (m.n - 1) + (0.0,),
        (1, 2, 3, 4), (5, 1, 6), (7, 8, 9),
    )  # fmt: skip
    raw = A.health_bytes(health, m)
    got = wire.decode(raw[:-1], m)
    assert (got.asks, got.giveups, got.turns, got.aux, got.ambiguous, got.tgt) == (
        health.asks, health.giveups, health.turns, health.aux, health.ambiguous, health.tgt,
    )  # fmt: skip
    assert wire.encode(got, m) == raw
