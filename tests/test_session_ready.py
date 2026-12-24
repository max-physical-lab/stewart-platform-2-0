"""Session.open's readiness (host/session/ready.py) and Session.drive_power's release retry on the emulated G474 (host/emu/emulator.py, through the real link:
host/rtclient/machine.py over a pty). Link time runs at SCALE of wall time; every time below is link seconds. A test's own gate
(`Late`) answers the status with legs not yet valid or the clock not fitted, as the real G474 does before its first host frames."""

import dataclasses

import numpy as np
import pytest

from host.session import machsel, ready
from host.session.host import Reading
from tests.emufix import SCALE, cold_fixture, powered
from host.served import realsession
from host.base.linkvocab import LinkError, Status
from host.served.realsession import Session


class Late:
    """The machine's status, not ready until `delay` link s after it is gated; `never` legs stay without a valid read. Only the machine's own
    `status` is replaced: the machine keeps its type, so the session runs the runner it would (host/served/rtrun.py picks RtRunner for an
    RtMachine; a wrapper object hid it, and the Python RealRunner was started over the daemon's machine, #1284)."""

    def __init__(self, machine, clock, delay: float = 0.0, never=()):
        self.real, self.clock, self.never = machine.status, clock, tuple(never)
        self.until = clock.now() + delay
        self.early = 0  # statuses answered while not ready
        machine.status = self.status

    def status(self):
        st = self.real()
        q, t = st.q.copy(), st.t.copy()
        if self.clock.now() < self.until:
            q[:], t[:] = np.nan, np.nan
        for leg in self.never:
            q[leg], t[leg] = np.nan, np.nan
        if not np.isfinite(q).all():
            self.early += 1
        return dataclasses.replace(st, q=q, t=t)


@pytest.fixture
def gated(monkeypatch):
    """`gate(**kw)`: the next Session.open's machine is wrapped in Late(**kw); returns the wrapper once it is built."""
    real = machsel.open_machine
    box = {}

    def gate(**kw):
        def open_machine(spec, calib, clock, log=None, emu=None, link_timeout=None, adoptable=frozenset()):
            m, e = real(spec, calib, clock, log, emu, link_timeout, adoptable)
            box["m"] = Late(m, clock, **kw)
            return m, e

        monkeypatch.setattr(realsession.machsel, "open_machine", open_machine)
        return box

    return gate


def _valid(st) -> bool:
    return bool(np.isfinite(st.q).all() and np.isfinite(st.t).all())


def test_open_returns_when_every_leg_reads_and_the_clock_is_mapped():
    s = Session.open(machsel.parse("emu"), scale=SCALE, prepare=False, emu=powered({}))
    try:
        st = s.status()
        assert _valid(st), (st.q, st.t)
        with s.runner.lock:
            assert s.host.enc is not None  # the host has mapped the clock
    finally:
        s.close()


def test_a_first_status_that_is_not_ready_makes_open_wait(gated):
    box = gated(delay=2.0)
    s = Session.open(machsel.parse("emu"), scale=SCALE, prepare=False, emu=powered({}))
    try:
        late = box["m"]
        assert late.early > 0  # open saw statuses that were not ready, and waited through them
        assert s.clock.now() >= late.until  # and returned only once the delay had passed
        assert _valid(s.status())
    finally:
        s.close()


def test_a_platform_read_once_is_not_ready_until_its_second_read_says_it_stands():
    """#1924: the rate of a first read was filled in as zero, so the start check found a moving platform at rest."""
    q, t = np.zeros(6), np.ones(6)
    st = Status(t, q, state="stopped")
    once = Reading.first(t, q)
    (why,) = ready.missing(st, once, None)
    assert "at rest" in why and "read twice" in why
    assert ready.missing(st, once.update(Status(t + 0.01, q)), None) == []
    (why,) = ready.missing(st, once.update(Status(t + 0.01, q + 0.001)), None)
    assert "it is moving" in why


def test_open_names_the_legs_that_never_read(gated):
    gated(never=(2,))
    with pytest.raises(LinkError, match=r"not ready after 1 s: missing legs \[2\]"):
        Session.open(machsel.parse("emu"), scale=SCALE, prepare=False, emu=powered({}), ready_timeout=1.0)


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


cold = cold_fixture("cold")


@pytest.fixture
def refusing(cold, monkeypatch):
    """The machine refuses `refusals` releases; the host's rules pass (host/safety/powerrules.py would refuse a release while this cold
    emulator is off, "not while off", before the machine is asked): what is tested is the release's retry over the machine's refusals."""
    from host.served import realsession

    monkeypatch.setattr(realsession.powerrules, "check", lambda *a, **k: None)
    real = cold.machine.power
    rig = {}

    def install(refusals: int) -> Refusing:
        rig["r"] = Refusing(cold.machine, refusals)
        cold.machine.power = rig["r"]
        return rig["r"]

    yield install
    cold.machine.power = real


def test_a_release_is_asked_again_while_the_machine_refuses_it(cold, refusing):
    r = refusing(refusals=2)
    cold.drive_power("release")
    assert r.calls == ["release"] * 3  # two refusals, then accepted
    assert cold.mode == "idle"


def test_a_release_gives_up_when_the_patience_is_out(cold, refusing):
    r = refusing(refusals=99)
    with pytest.raises(ValueError, match="refused"):
        cold.drive_power("release", patience=0.5)
    assert 2 <= len(r.calls) <= 4  # asked again 0.2 link s apart, then the last refusal is raised


def test_a_release_the_machine_finds_off_is_done_without_a_second_ask(cold, refusing):
    r = refusing(refusals=0)

    def off_refuses(action, *a):
        r.calls.append(action)
        raise ValueError("release: not while off")

    cold.machine.power = off_refuses
    cold.drive_power("release")  # (idempotent: already off is what a release asks for)
    assert r.calls == ["release"]


def test_a_release_the_rules_refuse_while_the_platform_moves_is_asked_again(cold, refusing, monkeypatch):
    from host.base.refused import Refused
    from host.served import realsession

    r = refusing(refusals=0)
    told = []

    def rules(action, v, c):
        told.append(action)
        if len(told) < 3:
            raise Refused("release: the platform is moving", code="moving")

    monkeypatch.setattr(realsession.powerrules, "check", rules)
    cold.drive_power("release")
    assert len(told) == 3 and r.calls == ["release"]


def test_a_release_the_rules_refuse_for_another_reason_is_raised_at_once(cold, refusing, monkeypatch):
    from host.base.refused import Refused
    from host.served import realsession

    r = refusing(refusals=0)
    told = []

    def rules(action, v, c):
        told.append(action)
        raise Refused("release: other", code="other")

    monkeypatch.setattr(realsession.powerrules, "check", rules)
    with pytest.raises(Refused):
        cold.drive_power("release")
    assert len(told) == 1 and r.calls == []
