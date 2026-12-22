"""#1303 (behaviour:doubt_hook): on sp2-daemon a guard trip reaches the runner's doubt seam once, on its rising edge, from a real daemon on the
emulated G474 (host/served/rtrun.py on_telemetry). The keeper's side of the seam, every leg doubted and marked, is tests/test_rtrun_trip_doubt.py.
#1517: the trip's lifecycle on the same daemon, what tests/test_brake_emu.py checks on the Python runner: a fault, not the host's death; the
drives told stop and every one still enabled (#953); the report names it; the next Enable clears it."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from host.rtclient.machine import RtMachine
from host.served.realsession import Session
from host.served.rtrun import RtRunner
from host.session import machsel
from tests.emufix import SCALE, powered
from tests.realws import enable_at_rest
from tests.rtstub import sp2_daemon_binary
from tests.waiting import wait_until


@contextmanager
def _tripped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Session, RtRunner, list[tuple[str, bool]]]]:
    """A session on a real sp2-daemon and the emulated G474, driving, then tripped by the daemon's own jump guard; `calls` is what reached the
    runner's doubt seam."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    sp2_daemon_binary()
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), prepare=False)
    try:
        runner = s.runner
        assert isinstance(s.machine, RtMachine) and isinstance(runner, RtRunner)
        calls: list[tuple[str, bool]] = []
        runner.doubt = lambda why, rotation: calls.append(
            (why, rotation)
        )  # (the seam the session wires to its keeper: keep_state)
        s.clock.sleep(3.0)
        s.drive_power("enable")
        assert s.wait_driving()
        client = s.machine.client
        assert client is not None
        # A trajectory whose first pose is 10 mm from the platform's (5 deg of crank against the guard's 2 deg a tick): the daemon's jump guard trips
        # on its first tick, by the daemon's own judgement. (The emulator's `fault 1 turn 1` was tried and dropped: the board goes to state `fault` on it at
        # once, and whether the daemon still sees one driven relabel frame first is a race; red in 4 of 5 runs, trace in job 33550,
        # max-physical-lab/stewart-platform-2-0#1492.)
        client.load_trajectory(1, 1.0 / 400.0, [[0.0, 0.0, 10.0, 0.0, 0.0, 0.0]] * 20)
        client.rpc("start_trajectory")
        wait_until(lambda: bool(calls), 10.0, "the daemon's trip at the seam", clock=s.clock)
        yield s, runner, calls
    finally:
        s.close()


def test_a_daemon_guard_trip_calls_the_doubt_seam_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _tripped(tmp_path, monkeypatch) as (s, runner, calls):
        assert isinstance(s.machine, RtMachine)  # (the daemon's machine: the trip is the daemon's)
        s.clock.sleep(1.0)  # (the trip stays latched in the telemetry: no second call)
        assert len(calls) == 1 and runner.tripped is not None, (calls, runner.tripped)
        assert calls[0][1] is False, "a jump guard's trip is no rotation alarm"


def test_a_daemon_guard_trip_is_a_fault_the_drives_stay_on_and_the_next_enable_clears_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#1517, through the live daemon (the Python runner's own is tests/test_brake_emu.py
    test_the_old_stop_dropped_the_speed_in_one_tick_the_guard_trips_and_the_hub_serves_on, whose Hold-at-speed trigger the daemon brakes instead)."""
    with _tripped(tmp_path, monkeypatch) as (s, runner, _):
        assert isinstance(s.machine, RtMachine)  # (the daemon's machine: the trip is the daemon's)
        assert runner.failed is None, runner.failed  # a fault, not the host's death
        assert runner.thread is not None and runner.thread.is_alive()
        assert runner.tripped is not None and runner.trips == 1, (runner.tripped, runner.trips)
        wait_until(
            lambda: bool(s.machine.log.events("rt_trip")),
            5.0,
            "the daemon's trip row in the client's log",
            clock=s.clock,
        )
        assert s.wait("stopped", 5.0), s.status()  # the drives told stop: braked and holding
        assert set(s.machine.status().drives) == {"on"}, (
            s.machine.status().drives
        )  # (#953: every drive still enabled, none released)
        assert s.report()["tripped"] == runner.tripped
        enable_at_rest(s)  # (the G474 refuses an Enable while the braked platform still moves: "moving")
        assert s.wait_driving()
        s.clock.sleep(0.1)
        assert runner.tripped is None and runner.failed is None and runner.trips == 1, (
            runner.tripped,
            runner.failed,
            runner.trips,
        )
