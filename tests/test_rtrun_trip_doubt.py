"""#1282: a guard trip under rtcore leaves the saved pose doubted. The daemon's trip shows in the telemetry; RtRunner calls its `doubt` seam once on
the trip's rising edge; realsession wires that seam to the keeper's trip_driven, which doubts
every leg and marks the file. Mutants: remove the edge call (RtRunner), remove the wiring (realsession), remove the mark (keeper)."""

from typing import Any, cast

import numpy as np

from host.served import sessionopen
from host.link.calmodel import Calib
from host.base.linkvocab import Status
from host.rtclient.protocol import FLAG_LINK_UP, FLAG_ROTATION, FLAG_TRIPPED, Telemetry
from host.safety import continuity as c
from host.safety.lastpose import Keeper
from host.served.rtrun import RtRunner
from tests.livestub import host_stub, session_stub
from tests.machinestub import MachineStub
from tests.manualclock import ManualClock

TRIP = "leg 3 read jumped a turn under drive"


class _Crank(MachineStub):
    """An RtMachine double (tests/machinestub.py) whose STATUS is an on G474 and whose daemon trip reason is TRIP: the one fields the chain reads."""

    last_trip = TRIP

    def status(self) -> Status:
        return Status(np.zeros(6), np.zeros(6), state="on")


def _snap(tripped: bool, trips: int = 0, rotation: bool = False) -> Telemetry:
    flags = FLAG_LINK_UP | (FLAG_TRIPPED if tripped else 0) | (FLAG_ROTATION if rotation else 0)
    return Telemetry(
        t_s=0.0,
        state="fault" if tripped else "on",
        board_state=None,
        mode_kind="hold",
        qok=0x3F,
        flags=flags,
        drives=("on",) * 6,
        pose=(0.0,) * 6,
        q_cmd=(0.0,) * 6,
        q_read=(0.0,) * 6,
        theta_s=0.0,
        jitter_p50_ms=0.0,
        jitter_p99_ms=0.0,
        jitter_max_ms=0.0,
        ticks=1,
        overruns=0,
        trips=trips,
        cfg=0,
        t_read=(0.0,) * 6,
        board_now_s=float("nan"),
        board_off_s=float("nan"),
        link_s=float("nan"),
        relabels=(0,) * 6,
        fw=1,
    )


def _runner(clock: ManualClock) -> RtRunner:
    return RtRunner(
        host_stub(), cast(Any, _Crank()), clock, rate=400.0
    )  # (a machine double: the runner's own type is the rtcore machine)


def test_a_daemon_trip_calls_the_seam_once_on_its_rising_edge():
    runner = _runner(ManualClock())
    calls: list[str] = []
    runner.doubt = lambda why, rotation: calls.append(why)
    runner.on_telemetry(_snap(tripped=False))
    assert calls == []  # no trip, no call
    runner.on_telemetry(_snap(tripped=True, trips=1))
    assert calls == [TRIP]
    runner.on_telemetry(_snap(tripped=True, trips=1))  # still latched in the telemetry: the same trip, not a new one
    assert len(calls) == 1
    runner.on_telemetry(_snap(tripped=False))
    runner.on_telemetry(_snap(tripped=True, trips=2))  # a second trip after a clear is a new edge
    assert len(calls) == 2


def _kinds(*snaps: Telemetry) -> list[bool]:
    runner, kinds = _runner(ManualClock()), []
    runner.doubt = lambda why, rotation: kinds.append(rotation)
    for s in snaps:
        runner.on_telemetry(s)
    return kinds


def test_the_kind_of_a_trip_is_the_frames_own_never_an_older_reasons():
    """The reason's text comes by another way and can be the last trip's; the kind decides whether the hold can be dismissed."""
    turned, other = (lambda n: _snap(True, n, rotation=True)), (lambda n: _snap(True, n))
    on = _snap(False, 1)
    assert _kinds(turned(1)) == [True]
    assert _kinds(other(1)) == [False]
    assert _kinds(turned(1), on, other(2)) == [True, False]
    assert _kinds(turned(1), other(2)) == [True, False], "no frame between the two trips was read"
    assert _kinds(other(1), turned(2)) == [False, True]
    assert _kinds(turned(2)) == [False], "a trip of an unknown kind came before it, unread"
    assert _kinds(_snap(False, rotation=True)) == []


def _keeper(tmp_path, clock: ManualClock) -> tuple[Keeper, str]:
    m = _Crank()
    m.clock = clock
    m.calib = Calib(legmap=(0, 1, 2, 3, 4, 5), sign=(1,) * 6, turns=(0,) * 6, zero=(0.0,) * 6)
    path = str(tmp_path / "last_pose.json")
    k = Keeper(cast(Any, m), path)  # the RtMachine double is cast, as _runner does
    c.seed_last_pose(path, [0.0] * 6, k.frame(), 1, 0.0, qok=0x3F)
    return k, path


def test_a_trip_doubts_every_leg_and_marks_the_file(tmp_path):
    k, path = _keeper(tmp_path, ManualClock())
    k.trip_driven(TRIP)
    assert k.held is not None and k.held.startswith("turn_doubt: guard trip (" + TRIP)
    assert k.doubted == tuple(range(6))
    k.housekeep(flush=True)  # the mark is written: the next pass holds every leg too
    lp = c.read_last_pose(path, k.frame())
    assert lp is not None and tuple(lp.doubt) == tuple(range(6))


def test_a_trip_under_rtcore_leaves_the_pose_doubted_through_the_real_wiring(tmp_path, monkeypatch):
    """The chain as the session builds it: keep_state wires the runner's `doubt` to the keeper's trip_driven; the daemon's trip doubts the pose."""
    monkeypatch.setattr(sessionopen, "own_file", lambda stem, boot_truth: str(tmp_path / f"{stem}.json"))
    clock = ManualClock()
    runner = _runner(clock)
    m = _Crank()
    m.clock = clock
    m.calib = Calib(legmap=(0, 1, 2, 3, 4, 5), sign=(1,) * 6, turns=(0,) * 6, zero=(0.0,) * 6)
    sess = session_stub(runner=runner, machine=m)
    sessionopen.keep_state(sess, True, False)
    assert runner.doubt == sess.keeper.trip_driven  # the wiring is the keeper's own seam
    runner.on_telemetry(_snap(tripped=True, trips=1))
    assert sess.keeper.held is not None and sess.keeper.doubted == tuple(range(6))
