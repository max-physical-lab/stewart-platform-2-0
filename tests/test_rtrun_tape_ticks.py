"""#1528: on the daemon path a recording's loop ticks (`meta.loop.ticks`, RtRunner.mark/since) are counted on the tape stream, the
stream its tape is filled from, not on the telemetry snapshot, which comes on a stream of its own (job 34778: up to 11 ticks off the tape
on main). A sample the daemon dropped (`tape_dropped`) is a tick, so a tick lost to the tape still shows as one its recording lacks.
Mutants: count on the snapshot's ticks; leave the daemon's drops out."""

from typing import Any, cast

from host.rtclient.protocol import FLAG_LINK_UP, TapeSample, Telemetry
from host.served.rtrun import RtRunner
from tests.livestub import host_stub
from tests.machinestub import MachineStub
from tests.manualclock import ManualClock

RATE = 800.0


class _Machine(MachineStub):
    """An RtMachine double whose every tape tick has a host time: its link time (the clock mapping is not what this test is about)."""

    def timed(self, samples: list[TapeSample]) -> list[tuple[float, TapeSample]]:
        return [(s.link_s, s) for s in samples]


class _Tape:
    """The host times, pose values and command ages handed to the recorder."""

    def __init__(self) -> None:
        self.rows: list[float] = []
        self.poses: list[tuple[float, ...]] = []
        self.ages: list[float] = []

    def record_tick(
        self, t: float, _theta: float, _q: Any, pose: Any, _stamp: Any, _read_q: Any, aim_age_ms: float
    ) -> None:
        self.rows.append(t)
        self.poses.append(tuple(pose))
        self.ages.append(aim_age_ms)


def _snap(ticks: int) -> Telemetry:
    return Telemetry(
        t_s=0.0,
        state="on",
        board_state=None,
        mode_kind="hold",
        qok=0x3F,
        flags=FLAG_LINK_UP,
        drives=("on",) * 6,
        pose=(0.0,) * 6,
        q_cmd=(0.0,) * 6,
        q_read=(0.0,) * 6,
        theta_s=0.0,
        jitter_p50_ms=0.0,
        jitter_p99_ms=0.0,
        jitter_max_ms=0.0,
        ticks=ticks,
        overruns=0,
        trips=0,
        cfg=0,
        t_read=(0.0,) * 6,
        board_now_s=float("nan"),
        board_off_s=float("nan"),
        link_s=float("nan"),
        relabels=(0,) * 6,
        fw=1,
    )


def _batch(first: int, n: int) -> list[TapeSample]:
    return [
        TapeSample(i / RATE, (0.0,) * 6, (0.0,) * 6, i, 0, 0x3F, (0.0,) * 6, i / RATE, (float(i),) * 6, 2.5 * i)
        for i in range(first, first + n)
    ]


def _recorded(machine: _Machine, drop: int) -> tuple[_Tape, dict[str, Any]]:
    """A recording over two tape batches (8 and 5 ticks) while the snapshot, on its own stream, says 100 then 112; `drop` samples the
    daemon reports dropped in between. Its ticks as realrecord counts them: between the counters the tap's two switches return."""
    runner = RtRunner(host_stub(), cast(Any, machine), ManualClock(), rate=RATE)
    runner.on_telemetry(_snap(100))
    runner.on_tape(_batch(0, 4))  # before the recording: neither its tape nor its ticks
    tape = _Tape()
    mark = runner.set_recording([], tape)
    runner.on_tape(_batch(4, 8))
    if drop:
        machine.handle_event({"event": "tape_dropped", "dropped": drop})
    runner.on_telemetry(_snap(112))
    runner.on_tape(_batch(12 + drop, 5))
    end = runner.set_recording(None, None)
    loop = {**runner.since(mark), "ticks": end[0] - mark[0]}
    runner.on_tape(_batch(17 + drop, 3))  # after it: not its own
    return tape, loop


def test_a_recordings_ticks_are_the_ticks_its_tape_holds():
    tape, loop = _recorded(_Machine(), drop=0)
    # (the snapshot's delta, 12, is not the tape's)
    assert len(tape.rows) == 13 and loop["ticks"] == 13, (len(tape.rows), loop)


def test_each_tape_tick_keeps_its_own_pose_and_command_age_not_the_latest_telemetrys():
    runner = RtRunner(host_stub(), cast(Any, _Machine()), ManualClock(), rate=RATE)
    runner.on_telemetry(_snap(100))
    tape = _Tape()
    runner.set_recording([], tape)
    runner.on_tape(_batch(4, 3))
    assert tape.poses == [(4.0,) * 6, (5.0,) * 6, (6.0,) * 6] and tape.ages == [10.0, 12.5, 15.0]


def test_a_tick_the_daemon_dropped_from_the_tape_is_one_the_recording_lacks():
    tape, loop = _recorded(_Machine(), drop=2)
    assert len(tape.rows) == 13 and loop["ticks"] == 15, (len(tape.rows), loop)


def test_skipped_is_none_not_a_measured_zero():
    """#1725: the daemon's telemetry carries ticks/overruns/trips and no skipped count (host/rtclient/protocol.py Telemetry), so the
    runner never measured one: since() and jitter() say None, never a 0 that reads as measured (rule 13)."""
    runner = RtRunner(host_stub(), cast(Any, _Machine()), ManualClock(), rate=RATE)
    runner.on_telemetry(_snap(10))
    mark = runner.mark()
    runner.on_telemetry(_snap(20))
    assert runner.since(mark)["skipped"] is None
    assert runner.jitter()["skipped"] is None
