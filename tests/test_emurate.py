"""host/served/emurate.py: an emulated hub runs its link time below the rate asked when nobody uses it (#589) or the emulator cannot keep up (#653),
and gets the user's rate back the moment it is used or the emulator can run it."""

from types import SimpleNamespace
from tests.livestub import live_stub

import pytest

from kin.crank import ZERO
from hwc.motor.clock import Clock
from hwc.serve.machine import emurate as rates
from hwc.serve.machine.modes import Hold
from host.served.emurate import RateGovernor
from tests.livestub import LeaseStub


def _live(clock: Clock, **over):
    st = SimpleNamespace(state="off", drives=("off",) * 6)
    host = SimpleNamespace(mode=Hold(ZERO))
    session = SimpleNamespace(
        clock=clock, emulator=object(), waiting=None, mode="idle", host=host, status=lambda: st, st=st
    )
    live = live_stub(session=session, lease=LeaseStub(holder=None), started_by=None)
    for k, v in over.items():
        setattr(live, k, v)
    return live


def test_an_unused_emulated_hub_slows_after_its_idle_time_and_is_restored_when_used():
    clock = Clock(1.0)
    live = _live(clock)
    t = RateGovernor(live, idle_s=10.0, k=0.05)
    t.look(0.0)
    t.look(9.0)
    assert clock.scale == 1.0 and not t.slowed  # (not yet idle long enough)
    t.look(10.0)
    assert clock.scale == 0.05 and t.slowed
    live.lease.holder = "page"
    t.look(11.0)
    assert clock.scale == 1.0 and not t.slowed  # a claim: the user's rate again


def test_the_hold_a_finished_move_leaves_is_idle_though_it_keeps_the_moves_name():
    clock = Clock(1.0)
    live = _live(clock)
    live.session.mode, live.session.host.mode = "move", Hold(ZERO, label="move")  # (#1086)
    t = RateGovernor(live, idle_s=0.0, k=0.05)
    t.look(0.0)
    t.look(1.0)
    assert clock.scale == 0.05 and t.slowed


@pytest.mark.parametrize(
    "use",
    [
        lambda live: setattr(live.lease, "holder", "page"),
        lambda live: setattr(live.session.st, "state", "enabling"),
        lambda live: setattr(live.session.host, "mode", object()),  # (a script, a stream, a trial: anything but a hold)
        lambda live: setattr(live, "started_by", "page"),
        lambda live: setattr(live.recs, "recording", object()),
    ],
    ids=["claimed", "state enabling", "mode", "started_by", "recording"],
)
def test_anything_in_use_keeps_the_users_rate(use):
    clock = Clock(1.0)
    live = _live(clock)
    use(live)
    t = RateGovernor(live, idle_s=0.0, k=0.05)
    t.look(0.0)
    t.look(100.0)
    assert clock.scale == 1.0 and not t.slowed


def test_a_real_machine_a_pause_and_the_users_own_rate_are_never_touched():
    real = _live(Clock(1.0))
    real.session.emulator = None  # (a real machine's clock is the world's)
    t = RateGovernor(real, idle_s=0.0, k=0.05)
    t.look(0.0)
    t.look(5.0)
    assert real.session.clock.scale == 1.0

    paused = Clock(1.0)
    paused.pause(True)
    t = RateGovernor(_live(paused), idle_s=0.0, k=0.05)
    t.look(0.0)
    t.look(5.0)
    assert paused.scale == 0 and not t.slowed  # (sim.pause is the user's)

    half = Clock(0.5)  # (a user's rate of 0.5 is theirs to run at: slowed from it and given back to it)
    t = RateGovernor(_live(half), idle_s=0.0, k=0.05)
    t.look(0.0)
    t.look(5.0)
    assert half.scale == 0.05 and t.slowed
    t.live.lease.holder = "page"
    t.look(6.0)
    assert half.scale == 0.5 and not t.slowed


def test_a_rate_the_user_sets_while_slowed_stands():
    clock = Clock(1.0)
    t = RateGovernor(_live(clock), idle_s=0.0, k=0.05)
    t.look(0.0)
    t.look(1.0)
    assert t.slowed
    clock.rate(0.25)  # (sim.timescale)
    t.look(2.0)
    assert clock.scale == 0.25 and not t.slowed


def test_a_pause_set_while_slowed_stays_and_the_throttle_lets_go():
    clock = Clock(1.0)
    live = _live(clock)
    t = RateGovernor(live, idle_s=0.0, k=0.05)
    t.look(0.0)
    t.look(1.0)
    assert t.slowed
    clock.pause(True)
    t.look(2.0)
    assert clock.scale == 0 and not t.slowed  # (the user's pause stands; resume gives their k)


def test_the_defaults_are_a_minute_and_a_twentieth():
    assert rates.IDLE_S == 60.0 and rates.IDLE_K == 0.05


class Mono:
    """A monotonic clock moved by hand."""

    t = 100.0

    def __call__(self) -> float:
        return self.t


def _window(g: RateGovernor) -> None:
    for _ in range(rates.WINDOW):
        g.look(0.0)


def _behind(capacity: float) -> tuple[Mono, Clock, RateGovernor]:
    """A claimed emulated hub whose world stands 0.2 s behind the line (held), the emulator saying it runs `capacity`."""
    m = Mono()
    clock = Clock(1.0, mono=m)
    clock.publish(0.0, capacity)
    m.t += 0.2
    live = _live(clock)
    live.lease.holder = "page"
    assert clock.held()
    return m, clock, RateGovernor(live)


def test_an_emulator_slower_than_asked_sets_the_rate_and_the_asked_rate_returns_when_it_can_run_it():
    _, clock, g = _behind(0.25)
    _window(g)
    assert clock.scale == pytest.approx(0.225) and clock.k == 1.0  # HEADROOM of what it runs; what was asked stands
    clock.publish(clock.linear(), 2.0)  # the load is gone: caught up, and able to run twice real time
    _window(g)
    assert clock.scale == 1.0 and clock.k == 1.0


def test_an_emulator_that_keeps_up_is_left_alone_and_a_held_one_drops_whatever_it_says_it_runs():
    m = Mono()
    clock = Clock(1.0, mono=m)
    clock.publish(0.0, 1.05)
    live = _live(clock)
    live.lease.holder = "page"
    g = RateGovernor(live)
    _window(g)
    assert not clock.held() and clock.scale == 1.0  # (0.9 × 1.05 is under 1, but nothing is held: no reason to slow)
    m.t += 0.2
    _window(g)
    assert clock.scale == pytest.approx(0.9)  # held at 1.0: it cannot run that


def test_the_rate_asked_while_the_emulator_sets_it_stands():
    _, clock, g = _behind(0.25)
    _window(g)
    clock.rate(0.1)  # (sim.timescale, under what the emulator runs)
    clock.publish(clock.linear(), 0.25)
    _window(g)
    assert clock.scale == 0.1 and clock.k == 0.1
