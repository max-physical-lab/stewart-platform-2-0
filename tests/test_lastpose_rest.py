"""host/safety/lastpose.py: what the drives sag to after a release is on disk before the motor supply takes the reads away (#907)."""

import math
import time
from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.link import wire
from host.safety import continuity as c
from host.safety import lastpose
from host.safety.lastpose import HOUSEKEEP, Keeper
from host.session import powerverb
from tests.livestub import live_stub, session_stub, stops_for
from tests.livestub import LeaseStub

SAG = math.radians(-10.0)  # leg 0, after the release: still for STILL, then to rest by REST
STILL, REST = 0.3, 1.0


class Bench:
    """A released machine in STATUS time: `t` is the clock and the newest STATUS's stamp; `sag` is leg 0's angle at `t`."""

    def __init__(self, tmp_path, sag) -> None:
        self.t, self.state, self.qok, self.sag = 0.0, "on", 0x3F, sag
        self.machine = SimpleNamespace(
            clock=SimpleNamespace(now=lambda: self.t),
            status=self.status,
            qok=0x3F,
            rx=0.0,
            lost=None,
            jumps=0,
            driven_jumps=(0,) * 6,
            hold_enable=None,
            calib=SimpleNamespace(sign=[1] * 6, turns=[0] * 6, rev=0),
        )
        self.path = str(tmp_path / "last_pose.json")
        self.keeper = Keeper(cast(Any, self.machine), self.path)
        c.seed_last_pose(self.path, [0.0] * 6, self.keeper.frame(), 1, 0.0, qok=0x3F)
        self.keeper.housekeep()  # on: the continuity trail starts

    def status(self):
        q = [0.0 if self.state == "on" else self.sag(self.t)] + [0.0] * 5
        return SimpleNamespace(state=self.state, q=q, drives=[self.state] * 6)

    def tick(self, _s: float = HOUSEKEEP) -> None:
        self.t += HOUSEKEEP
        self.machine.rx, self.machine.qok = self.t, self.qok

    def release(self) -> None:
        self.state, self.t0 = "off", self.t
        self.tick()

    def written(self) -> float:
        lp = c.read_last_pose(self.path, self.keeper.frame())
        assert lp is not None
        return lp.q[0]


def sag(t: float) -> float:
    return SAG * min(1.0, max(0.0, (t - 0.1 - STILL) / (REST - STILL)))


def test_the_sag_after_a_release_is_written_once_it_rests(tmp_path):
    b = Bench(tmp_path, sag)
    b.tick()
    b.release()
    while b.t < 1.9:  # (less than a period after the stop's write: the paced write is not due)
        b.keeper.housekeep()
        b.tick()
    assert b.written() == pytest.approx(SAG)
    seq = b.keeper.seq
    for _ in range(10):
        b.tick()
        b.keeper.housekeep()
    assert b.keeper.seq == seq  # (at rest once: written once)


def motor_off(b: Bench) -> float:
    """`power motor off` on this machine -> what the file held when the supply was cut."""
    at_cut = []

    def motor_power(level):
        at_cut.append(b.written())
        return wire.MpwrState(on=False, ms=40, dwell_ms=900)

    machine = SimpleNamespace(motor_power=motor_power)
    session = session_stub(machine=machine, mode="idle", keeper=b.keeper)
    live = live_stub(rig_kind="platform", crank=None, session=session, hold=lambda: None, lease=LeaseStub(holder="t"))
    live.stops = stops_for(live)
    powerverb.power(live, {"type": "power", "action": "motor", "state": "off"})
    return at_cut[0]


def test_motor_off_right_after_a_release_waits_for_the_sag_and_writes_it(tmp_path, monkeypatch):
    b = Bench(tmp_path, sag)
    b.tick()
    b.release()  # the reads have not moved yet, and no housekeeping pass has seen the release
    monkeypatch.setattr(lastpose.time, "sleep", b.tick)
    assert motor_off(b) == pytest.approx(SAG)


@pytest.mark.parametrize("case", ["never at rest", "no reads"])
def test_motor_off_is_never_held_longer_than_the_wait(tmp_path, monkeypatch, case):
    b = Bench(tmp_path, lambda t: math.radians(math.sin(20 * t)))
    b.tick()
    b.release()
    if case == "no reads":
        b.machine.qok = 0
    monkeypatch.setattr(lastpose, "FLUSH_WAIT_S", 0.3)
    t0 = time.monotonic()
    motor_off(b)  # (asserts the cut was made)
    assert time.monotonic() - t0 < 10 * lastpose.FLUSH_WAIT_S  # (the bound that ends it, ten times over)


def _marked(b: Bench) -> bool:
    lp = c.read_last_pose(b.path, b.keeper.frame())
    assert lp is not None
    return lp.rest


def _settle(b: Bench, until: float = 1.9) -> None:
    while b.t < until:
        b.keeper.housekeep()
        b.tick()


def test_a_pose_written_at_a_settled_rest_is_marked_and_one_written_while_driving_is_not(tmp_path):
    """#693: the wiring check judges only a pose the host saw standing still; a plate that held and then lost its power sags after the cut."""
    b = Bench(tmp_path, sag)
    assert not _marked(b)  # (a seed: the plate may still move)
    b.tick()
    b.release()
    _settle(b)
    assert b.written() == pytest.approx(SAG) and _marked(b)
    b.state = "on"  # driven again: the periodic write follows the reads, and says nothing of rest
    _settle(b, b.t + 3.0)
    assert b.written() == pytest.approx(0.0) and not _marked(b)


def test_a_rest_that_did_not_move_is_marked_once_when_the_file_does_not_say_it(tmp_path):
    """A file from before the mark (or a stop's write) is upgraded when the plate has stood still, without a move, and only once."""
    b = Bench(tmp_path, lambda t: 0.0)
    assert not _marked(b)
    b.tick()
    b.release()
    seq = b.keeper.seq
    _settle(b)
    assert _marked(b) and b.keeper.seq == seq + 2  # (the stop's write, then the rest's)
    _settle(b, b.t + 2.0)
    assert b.keeper.seq == seq + 2


def test_an_enable_right_after_a_move_is_not_held_by_the_reference_file_still_behind_it(tmp_path):
    """#944: a move past a quarter turn, stop, Enable at once: no housekeeping pass has written the new pose yet. The keeper has followed the reads
    since it judged the file, and no relabel came since: the move is the crank's own, as the writes judge it."""
    b = Bench(tmp_path, lambda _t: math.radians(12.4))  # leg 0 as the move left it, the drives not on
    b.state = "stopped"
    b.tick()
    b.keeper.check()
    assert b.keeper.held is None and b.machine.hold_enable is None


@pytest.mark.parametrize("why", ["relabel", "new session", "waiting for a turn"])
def test_the_file_still_judges_reads_the_keeper_did_not_follow(tmp_path, why):
    b = Bench(tmp_path, lambda _t: math.radians(12.4))
    b.state = "stopped"
    b.tick()
    keeper = b.keeper
    if why == "relabel":
        b.machine.jumps = 1
    elif why == "new session":
        keeper = Keeper(cast(Any, b.machine), b.path)
    else:
        keeper.paused = True
    keeper.check()
    assert keeper.held is not None and "leg 0 ambiguous" in keeper.held
