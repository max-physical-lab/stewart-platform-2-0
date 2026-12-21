"""The reference's doubt across a hub restart and a rezero commit: a leg marked in doubt holds Enable through a restart, a commit of other legs
leaves it held, and only a commit that proves it lifts the hold (#935). The whole-turn read under drive that marks a leg is the daemon's trip
(tests/test_rtrun_trip_doubt.py)."""

from types import SimpleNamespace
from typing import Any, cast

from host.link import wire
from host.link.calmodel import TURN
from host.safety import continuity as c
from host.safety.lastpose import Keeper


def _machine():
    """The machine a Keeper reads, standing exactly where its reference says."""
    calib = SimpleNamespace(sign=[1] * 6, turns=[0] * 6, rev=0)
    m = SimpleNamespace(
        clock=SimpleNamespace(now=lambda: 0.0),
        qok=wire.QOK_ALL,
        lost=None,
        rx=0.0,
        hold_enable=None,
        jumps=0,
        calib=calib,
    )
    m.status = lambda: SimpleNamespace(state="stopped", q=[0.0] * 6)
    return cast(Any, m)


def test_a_marked_leg_holds_through_a_restart_and_only_its_own_proof_lifts_it(tmp_path):
    p = str(tmp_path / "last_pose.json")
    m = _machine()
    k = Keeper(m, p)
    c.seed_last_pose(
        p, [0.0] * 6, k.frame(), 1, 0.0, qok=wire.QOK_ALL, doubt=(2,)
    )  # the mark a run before this one left
    last = c.read_last_pose(p, k.frame())
    assert last is not None and last.doubt == (2,) and last.q == (0.0,) * 6

    k.check()
    assert k.held is not None and "continuity leg 2" in k.held and m.hold_enable == k.held and k.doubted == (2,)

    again = Keeper(_machine(), p)  # a hub restart: the angles agree with the file
    again.check()
    assert again.held is not None and "continuity leg 2" in again.held and again.doubted == (2,)
    again.housekeep()
    assert c.read_last_pose(p, again.frame()) == last  # and no periodic write wipes the mark

    again.seed(
        again.machine.calib, None, proved=[0, 1, 3, 4, 5]
    )  # a commit of the other legs proves nothing about this one (#935)
    kept = c.read_last_pose(p, again.frame())
    assert (
        again.held is not None
        and again.machine.hold_enable == again.held
        and again.doubted == (2,)
        and kept is not None
        and kept.doubt == (2,)
    )

    again.seed(again.machine.calib, None, proved=[2])  # the turn resolved
    cleared = c.read_last_pose(p, again.frame())
    assert again.held is None and again.machine.hold_enable is None and cleared is not None and cleared.doubt == ()


def test_a_commit_of_another_leg_keeps_a_leg_the_continuity_check_found_a_turn_off(tmp_path):
    m = _machine()
    k = Keeper(m, str(tmp_path / "last_pose.json"))
    c.seed_last_pose(k.path, [0.0] * 6, k.frame(), 1, 0.0, qok=wire.QOK_ALL)
    m.status = lambda: SimpleNamespace(state="stopped", q=[0.0, TURN, 0.0, 0.0, 0.0, 0.0])
    k.check()
    assert k.doubted == (1,)
    k.seed(m.calib, None, proved=[0])
    kept = c.read_last_pose(k.path, k.frame())
    assert k.doubted == (1,) and m.hold_enable == k.held and kept is not None and kept.doubt == (1,)
