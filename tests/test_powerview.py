"""host/safety/powerview.py: the View's crank speed is the fastest of the legs that read: one unread leg neither hides a moving one
nor reads as one."""

from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from hwc.motor.linkvocab import Status
from host.safety import powerrules as R
from host.safety import powersteps as S
from host.safety import powerview
from hwc.serve.machine.reading import Reading
from host.session.ready import missing
from tests.livestub import host_stub, resting_machine


def _enc(rates: list[float]) -> Reading:
    """The host's reads with these rates; a leg with none (NaN) was not read."""
    qd = np.array(rates)
    return Reading(np.where(np.isfinite(qd), 1.0, np.nan), np.zeros(6), qd)


def test_one_unread_leg_does_not_hide_the_others_speed():
    speed = powerview.fastest_crank(_enc([np.nan, 0.0, 2.0, 0.0, 0.0, 0.0]))
    assert speed == 2.0
    assert (
        R.verdict("release", R.View("on", ("on",) * 6, False, 0x3F, crank_speed=speed), R.Ctx("real")).code == "moving"
    )


def test_no_leg_reading_is_no_speed():
    assert powerview.fastest_crank(_enc([np.nan] * 6)) is None
    assert powerview.fastest_crank(_enc([-3.0, 1.0, 0, 0, 0, 0])) == 3.0


def test_the_view_reads_the_speed_through_the_helper_not_through_a_bare_max():
    """#649 was in the wiring: `view` took np.abs(qd).max(), which one NaN leg turned into NaN, so a moving drive read as no speed."""
    st = SimpleNamespace(state="on", drives=("on",) * 6, clearable=False, q=np.zeros(6), t=np.zeros(6))
    machine = resting_machine(status=lambda: st)
    host = SimpleNamespace(enc=_enc([np.nan, 0.0, 2.0, 0.0, 0.0, 0.0]), lost=None)
    v = powerview.view(cast(Any, host), machine)
    assert v.crank_speed == 2.0


def test_a_lost_link_offers_nothing():
    """#730: in a `link lost` fault `next` said `power release`, which the machine always refused (`link is down`)."""
    st = SimpleNamespace(state="fault", drives=("on",) * 6, clearable=False, q=np.zeros(6), t=np.zeros(6))
    machine = resting_machine(status=lambda: st, motor_supply=lambda: "off", lost="link lost: silent 250 ms")
    v = powerview.view(cast(Any, SimpleNamespace(enc=None, lost=None)), machine, recal=())
    ctx = R.Ctx("real")
    assert S.next_steps(v, ctx) == []
    for action in ("enable", "clear"):
        r = R.verdict(action, v, ctx)
        assert r.code == "link_down" and "link is down (link lost: silent 250 ms)" in r.message, action
    assert R.verdict("stop", v, ctx).ok and R.verdict("release", v, ctx).ok  # (a release is the machine's to refuse)


def test_the_view_is_one_instant_not_the_speed_of_one_reading_with_the_pose_of_the_next():
    """#1982: a tick landing between the speed read and the lost-pose read paired rest (leg 0 unread, the rest still) with the pose it
    had just found (leg 0 read once, its speed unknown), and Enable passed on a pair that never held together."""
    st = Status(np.full(6, 1.0), np.zeros(6), state="stopped", drives=("on",) * 6)
    machine, ctx = resting_machine(status=lambda: st), R.Ctx("real")
    unread = Reading(
        np.array([np.nan, 1.0, 1.0, 1.0, 1.0, 1.0]), np.zeros(6), np.array([np.nan, 0.0, 0.0, 0.0, 0.0, 0.0])
    )
    read_once = Reading(np.full(6, 1.0), np.zeros(6), np.array([np.nan, 0.0, 0.0, 0.0, 0.0, 0.0]))
    host = SimpleNamespace(enc=unread, lost="crank angles have no platform pose")

    class TickOnExit:
        """A lock whose leaving is the tick: what the view reads after it is the next reading (#1982's fake lock)."""

        def __enter__(self):
            return self

        def __exit__(self, *exc: object) -> None:
            host.enc, host.lost = read_once, None

    before = powerview.view(cast(Any, host), machine)
    assert R.verdict("enable", before, ctx).code == "pose_unknown"
    host.enc, host.lost = read_once, None  # (the tick: the leg's first read arrived, the pose is known again)
    after = powerview.view(cast(Any, host), machine)
    assert R.verdict("enable", after, ctx).code == "moving"  # (one read is no speed, #1924)
    host.enc, host.lost = unread, "crank angles have no platform pose"
    mixed = powerview.view(cast(Any, host), machine, lock=TickOnExit())
    assert mixed.pose_lost == before.pose_lost and mixed.crank_speed == before.crank_speed
    assert R.verdict("enable", mixed, ctx).code == "pose_unknown"  # (the reading before the tick, whole)


def test_a_leg_read_once_is_not_known_to_be_at_rest_so_enable_and_release_wait_for_its_second_read():
    """#1924: one read has no rate; taken as zero, a platform nobody had measured was offered Enable while it moved."""
    first = Status(np.full(6, 1.0), np.zeros(6), state="stopped", drives=("on",) * 6)
    machine, ctx = resting_machine(status=lambda: first), R.Ctx("real")

    def seen(enc: Reading) -> R.View:
        return powerview.view(host_stub(enc=enc), machine)

    v = seen(Reading.first(first.t, first.q))
    assert [R.verdict(a, v, ctx).code for a in ("enable", "release")] == ["moving"] * 2 and R.verdict("stop", v, ctx).ok
    assert S.next_steps(v, ctx) == ["power enable (once at rest)"]
    one_new = Reading(first.t, first.q, np.array([0.0, 0.0, np.nan, 0.0, 0.0, 0.0]))
    assert R.verdict("enable", seen(one_new), ctx).code == "moving"
    assert R.verdict("enable", seen(one_new.update(Status(first.t + 0.01, first.q))), ctx).ok


def test_a_leg_that_falls_silent_while_it_turns_does_not_read_as_moving_for_ever():
    """#1968: a leg with no read keeps the rate of its last two, so after a Stop Enable and Release were refused as `moving` while it
    stayed unread, and the leg's reboot waits for the Release."""
    t, q, turning = np.full(6, 1.0), np.zeros(6), np.eye(6)[2]
    enc = Reading.first(t, q).update(Status(t + 0.02, q + 0.02 * turning))  # leg 2 at 1 rad/s, the others at rest

    def after(st: Status) -> R.View:
        return powerview.view(host_stub(enc=enc), resting_machine(status=lambda: st, qok=0b111011))

    v = after(Status(t + 0.02, q, state="stopped", drives=("on",) * 6))
    ctx = R.Ctx("real")
    assert v.crank_speed == pytest.approx(1.0) and R.verdict("release", v, ctx).code == "moving"
    gone = np.where(turning, np.nan, 0.0)
    silent = Status(t + 0.04 + gone, q + gone, state="stopped", drives=("on",) * 6)
    enc = enc.update(silent)
    v = after(silent)
    assert R.verdict("release", v, ctx).ok and R.verdict("enable", v, ctx).code == "qok_bad"
    assert S.next_steps(v, ctx) == ["power release"]
    assert missing(silent, enc, None) == ["legs [2] (no valid encoder read: is the motor power on?)"]
    enc = enc.update(Status(t + 0.06, q))  # it answers again: one read is no speed
    assert R.verdict("release", after(Status(t + 0.06, q, state="stopped", drives=("on",) * 6)), ctx).code == "moving"
