"""Session.open's readiness (host/session/ready.py) and Session.drive_power's release retry on the emulated G474 (host/emu/emulator.py, through the real link:
host/rtclient/machine.py over a pty). Link time runs at SCALE of wall time; every time below is link seconds. A test's own gate
(`Late`) answers the status with legs not yet valid or the clock not fitted, as the real G474 does before its first host frames."""

import dataclasses
from collections.abc import Sequence
from types import SimpleNamespace

import numpy as np
import pytest

from host.session import machsel, ready
from host.session.host import Reading
from tests.emufix import SCALE, cold_fixture, powered
from host.served import realsession
from host.base.linkvocab import LinkError, Status
from host.rules.opening import Opening
from host.served.realsession import Session
from host.session.ready import NotReady, await_ready
from tests.livestub import host_stub, resting_machine, session_stub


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


TIMEOUT = 15.0  # link s


def _opening(*, supply, enc_at: float = 0.0, lost: str | None = None, dead: Sequence[int] = range(6)):
    """`await_ready` on a session at rest whose legs `dead` give no read, in link time that passes only as it waits -> how long it waited and what it
    said (None: ready). `supply(t)`: what the G474 has said of the motor supply's switch by then; `enc_at`: when the host has its clock map."""
    now = [0.0]
    q = np.zeros(6)
    q[list(dead)] = np.nan
    enc = Reading(q, q, q)

    def sleep(dt: float) -> None:
        now[0] += dt
        assert now[0] < 2 * TIMEOUT, "the wait has no end"
        host.enc = enc if now[0] >= enc_at else None

    host = host_stub(enc=enc if enc_at == 0.0 else None)
    machine = resting_machine(status=lambda: Status(q, q, state="off"), motor_supply=lambda: supply(now[0]), lost=lost)
    s = session_stub(host=host, machine=machine, clock=SimpleNamespace(now=lambda: now[0], sleep=sleep))
    try:
        await_ready(s, TIMEOUT)
    except NotReady as e:
        assert e.legs == list(dead) and e.link == lost
        return now[0], str(e)
    return now[0], None


def test_a_supply_known_to_be_off_ends_the_wait_at_once():
    waited, said = _opening(supply=lambda t: "off")
    assert (
        waited == 0.0 and said is not None and "the motor supply is off" in said and "legs [0, 1, 2, 3, 4, 5]" in said
    )


@pytest.mark.parametrize("known", [None, "on"])
def test_a_supply_that_is_not_known_or_on_keeps_the_whole_wait(known):
    waited, said = _opening(supply=lambda t: known)
    assert (
        waited >= TIMEOUT
        and said is not None
        and said.startswith("not ready after 15 s: missing legs [0, 1, 2, 3, 4, 5]")
    )


def test_the_wait_ends_when_the_board_says_that_the_supply_is_off():
    waited, said = _opening(supply=lambda t: "off" if t >= 1.0 else None)
    assert 1.0 <= waited < 1.1 and said is not None


def test_a_dark_machine_is_still_waited_for_until_the_host_has_its_clock_map():
    waited, said = _opening(supply=lambda t: "off", enc_at=2.0)
    assert 2.0 <= waited < 2.1 and said is not None and "clock map" not in said


def test_a_link_that_is_down_is_waited_for_whatever_the_board_said_of_its_supply():
    waited, said = _opening(supply=lambda t: "off", lost="no STATUS for 2 s")
    assert waited >= TIMEOUT and said is not None and "the link (no STATUS for 2 s)" in said


def test_a_drive_that_still_reads_is_not_a_dark_machine():
    """The supply's capacitors, or a drive fed past the switch: which legs are missing is not known yet."""
    waited, said = _opening(supply=lambda t: "off", dead=(2,))
    assert waited >= TIMEOUT and said is not None and "missing legs [2]" in said


def test_legs_that_read_are_ready_whatever_feeds_them():
    assert _opening(supply=lambda t: "off", dead=()) == (0.0, None)


def test_a_hub_on_a_dark_machine_is_up_without_waiting_for_reads_that_cannot_come(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    waits: list[float] = []

    def timed(s, timeout: float) -> None:
        began = s.clock.now()
        try:
            await_ready(s, timeout)
        finally:
            waits.append(s.clock.now() - began)

    monkeypatch.setattr(realsession, "await_ready", timed)
    s = Session.opened(machsel.parse("emu"), Opening(scale=SCALE))
    try:
        assert s.waiting is not None and s.waiting.legs == list(range(6)) and "the motor supply is off" in s.waiting.why
        assert waits[0] < 5.0, f"the open waited {waits[0]:.1f} link s"
    finally:
        s.close()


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
