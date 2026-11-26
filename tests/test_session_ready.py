"""Session.open's readiness (host/ready.py) and Session.release_retry on the emulated G474 (host/emulator.py, through the real link:
host/realmachine.py over a pty). Link time runs at SCALE of wall time; every time below is link seconds. A test's own gate
(`Late`) answers the status with legs not yet valid or the clock not fitted, as the real G474 does before its first host frames."""

import dataclasses
import math
import os

import numpy as np
import pytest

from host import machsel, realsession
from host.host import Hold
from host.linkio import LinkError
from host.realsession import Session

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))  # 1.0: the wall clock itself (a timing run; the emulator must keep up)


class Late:
    """The machine's status, not ready until `delay` link s after it is wrapped; `never` legs stay without a valid read, and `no_clock`
    keeps `off` (the clock's fit) NaN. Everything else passes through to the real machine."""

    def __init__(self, machine, clock, delay: float = 0.0, never=(), no_clock: bool = False):
        self.m, self.clock, self.never, self.no_clock = machine, clock, tuple(never), no_clock
        self.until = clock.now() + delay
        self.early = 0  # statuses answered while not ready

    def __getattr__(self, name):
        return getattr(self.m, name)

    def status(self):
        st = self.m.status()
        q, t, off = st.q.copy(), st.t.copy(), st.off
        if self.clock.now() < self.until:
            q[:], t[:], off = np.nan, np.nan, math.nan
        for leg in self.never:
            q[leg], t[leg] = np.nan, np.nan
        if self.no_clock:
            off = math.nan
        if not np.isfinite(q).all() or math.isnan(off):
            self.early += 1
        return dataclasses.replace(st, q=q, t=t, off=off)


@pytest.fixture
def gated(monkeypatch):
    """`gate(**kw)`: the next Session.open's machine is wrapped in Late(**kw); returns the wrapper once it is built."""
    real = machsel.open_machine
    box = {}

    def gate(**kw):
        def open_machine(spec, calib, clock, log=None, emu=None, link_timeout=None):
            m, e = real(spec, calib, clock, log, emu, link_timeout)
            box["m"] = Late(m, clock, **kw)
            return box["m"], e

        monkeypatch.setattr(realsession.machsel, "open_machine", open_machine)
        return box

    return gate


def _valid(st) -> bool:
    return bool(np.isfinite(st.q).all() and np.isfinite(st.t).all() and math.isfinite(st.off))


def test_open_returns_when_every_leg_reads_and_the_clock_is_fitted():
    s = Session.open(machsel.parse("emu"), scale=SCALE, prepare=False)
    try:
        st = s.status()
        assert _valid(st), (st.q, st.t, st.off)
        with s.runner.lock:
            assert s.host.sync.now == st.now  # the fit is taken from this very status
    finally:
        s.close()


def test_a_first_status_that_is_not_ready_makes_open_wait(gated):
    box = gated(delay=2.0)
    s = Session.open(machsel.parse("emu"), scale=SCALE, prepare=False)
    try:
        late = box["m"]
        assert late.early > 0  # open saw statuses that were not ready, and waited through them
        assert s.clock.now() >= late.until  # and returned only once the delay had passed
        assert _valid(s.status())
    finally:
        s.close()


def test_open_names_the_legs_that_never_read(gated):
    gated(never=(2,))
    with pytest.raises(LinkError, match=r"not ready after 1 s: missing legs \[2\]"):
        Session.open(machsel.parse("emu"), scale=SCALE, prepare=False, ready_timeout=1.0)


def test_open_names_the_clock_when_it_is_never_fitted(gated):
    gated(no_clock=True)
    with pytest.raises(LinkError, match="the clock fit"):
        Session.open(machsel.parse("emu"), scale=SCALE, prepare=False, ready_timeout=1.0)


class Refusing:
    """machine.power with `release` refused (ValueError) `refusals` times, then accepted as a no-op (the drives are not touched)."""

    def __init__(self, machine, refusals: int):
        self.m, self.left, self.calls = machine, refusals, []

    def __call__(self, action, *args):
        self.calls.append(action)
        if action == "release":
            if self.left > 0:
                self.left -= 1
                raise ValueError("release: refused (a leg's read is old)")
            return None
        return self.m.power(action, *args)


@pytest.fixture(scope="module")
def cold():
    s = Session.open(machsel.parse("emu"), scale=SCALE, prepare=False)
    yield s
    s.close()


@pytest.fixture
def refusing(cold):
    real = cold.machine.power
    rig = {}

    def install(refusals: int) -> Refusing:
        rig["r"] = Refusing(cold.machine, refusals)
        cold.machine.power = rig["r"]
        return rig["r"]

    yield install
    cold.machine.power = real


def test_release_retry_retries_a_refused_release_then_holds(cold, refusing):
    r = refusing(refusals=2)
    assert cold.release_retry(tries=6, wait=0.2) is True  # off or fault after it
    assert r.calls == ["release"] * 3  # two refusals, then accepted
    assert isinstance(cold.host.mode, Hold) and cold.mode == "hold"


def test_release_retry_gives_up_after_tries(cold, refusing):
    r = refusing(refusals=99)
    with pytest.raises(ValueError, match="refused"):
        cold.release_retry(tries=3, wait=0.2)
    assert r.calls == ["release"] * 3
