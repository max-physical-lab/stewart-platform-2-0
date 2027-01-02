"""#1303 (log:host_died): on sp2-daemon, a host sync loop that ends for any reason other than a stop writes `host_died` with why it died and
tells the drives to stop, as the Python runner did (hwc/serve/machine/runner.py `_died`; its link reader's death raised into it). `runner.failed`
then means what host/served/reallive.py reads it as: the host died and its drives were told stop. A real daemon on the emulated G474."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
import threading

import psutil
import pytest

from host.served import sessionopen
from hwc.motor.linkvocab import LinkError
from hwc.motor.conn import RtError
from host.rtclient.machine import RtMachine
from host.served.realsession import Session
from host.served.rtrun import RtRunner
from host.session import machsel
from tests.emufix import SCALE, powered
from tests.machinestub import Answer
from tests.rtstub import sp2_daemon_binary, trip_jump_guard
from tests.waiting import wait_until


@contextmanager
def _driving(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    sp2_daemon_binary()
    s = sessionopen.open_session(
        machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), prepare=False
    )
    try:
        assert isinstance(s.machine, RtMachine) and isinstance(s.runner, RtRunner)
        s.clock.sleep(3.0)
        s.drive_power("enable")
        assert s.wait_driving()
        yield s
    finally:
        s.close()


def _dies_with_row_and_stop(s: Session, why: str) -> None:
    runner = s.runner
    wait_until(lambda: runner.failed is not None, 5.0, "the sync loop's death", clock=s.clock)
    rows = s.log.events("host_died")
    assert [r.get("why") for r in rows] == [why], (runner.failed, rows)
    assert s.wait("stopped", 5.0), f"the drives were not told stop after the host died: {s.machine.status().state}"
    wait_until(lambda: runner.failed == why, 5.0, f"failed == {why!r} once the stop is taken", clock=s.clock)
    assert _host_stop_rows(s) == [], "the stop reached the daemon: no stop_failed row is owed"


def _runs(proc: psutil.Process, binary: Path) -> bool:
    try:
        return Path(proc.exe()).resolve() == Path(binary).resolve()
    except psutil.Error:  # (a child that ended while listed)
        return False


def _host_stop_rows(s: Session) -> list[str]:
    return [str(r.get("why")) for r in s.log.events("stop_failed") if r.get("cause") == "host_died"]


def _raise(e: BaseException) -> Callable[[], None]:
    def boom() -> None:
        raise e

    return boom


def test_an_unexpected_error_in_the_sync_loop_logs_host_died_and_stops_the_drives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _driving(tmp_path, monkeypatch) as s:
        monkeypatch.setattr(s.runner, "mirror_host", _raise(ZeroDivisionError("a bug in the sync loop")))
        _dies_with_row_and_stop(s, "ZeroDivisionError: a bug in the sync loop")


def test_an_rt_error_in_the_sync_loop_logs_host_died_and_stops_the_drives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _driving(tmp_path, monkeypatch) as s:
        monkeypatch.setattr(s.runner, "mirror_host", _raise(RtError("the daemon did not answer")))
        _dies_with_row_and_stop(s, "RtError: the daemon did not answer")


def test_two_holds_in_a_row_without_an_answer_log_host_died_and_stop_the_drives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One is sent again in the next round (tests/test_stop_rests.py); after two the drives are told stop, by the same words as any other death."""
    with _driving(tmp_path, monkeypatch) as s:
        assert isinstance(s.machine, RtMachine) and s.machine.client is not None
        begin_rpc, asked = s.machine.client.begin_rpc, []

        def unheard(cmd: str, *a, **kw):
            if cmd != "hold":
                return begin_rpc(cmd, *a, **kw)
            asked.append(cmd)
            return Answer(RtError("no answer to the hold"))

        monkeypatch.setattr(s.machine.client, "begin_rpc", unheard)
        with s.runner.lock:
            s.runner.orders.hold()
        _dies_with_row_and_stop(s, "RtError: no answer to the hold")
        assert asked == ["hold", "hold"]


def test_a_failed_link_reader_logs_host_died_and_stops_the_drives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _driving(tmp_path, monkeypatch) as s:
        monkeypatch.setattr(RtMachine, "reader_failed", property(lambda _m: "the telemetry reader died"))
        _dies_with_row_and_stop(s, "RuntimeError: the telemetry reader died")


def test_a_dead_daemon_logs_host_died_and_a_stop_failed_row_for_the_stop_it_cannot_take(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The realistic reader death: the daemon itself is gone, so the host's stop cannot reach it. That is not swallowed (CLAUDE.md rule
    13): the stop row of the stop-row design says so with cause host_died, and `failed` says the stop did not reach the drives."""
    with _driving(tmp_path, monkeypatch) as s:
        assert isinstance(s.machine, RtMachine)
        [daemon] = [c for c in psutil.Process().children(recursive=True) if _runs(c, s.machine.binary.path)]
        machine, mirror, held, gone = s.machine, s.runner.mirror_host, threading.Event(), threading.Event()

        # a killed daemon's socket closes before its process can be reaped: the sync loop is held here until both are done, then looks
        def held_mirror() -> None:
            held.set()
            gone.wait(10.0)
            mirror()

        monkeypatch.setattr(s.runner, "mirror_host", held_mirror)
        assert held.wait(10.0)
        daemon.kill()
        wait_until(lambda: "exited" in str(machine.reader_failed), 10.0, "the daemon's exit")
        gone.set()
        wait_until(lambda: _host_stop_rows(s), 10.0, "the host's stop_failed row", clock=s.clock)
        [died] = [r.get("why") for r in s.log.events("host_died")]
        assert str(died).startswith("RuntimeError: sp2-daemon exited unexpectedly"), died
        [unsent] = _host_stop_rows(s)
        assert "did not reach sp2-daemon" in unsent and "host-quiet hold is the backstop" in unsent, unsent
        assert s.runner.failed == f"{died} ({unsent})", s.runner.failed


def test_while_the_host_death_stop_is_under_way_failed_never_says_the_drives_were_told_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stop can block up to the RPC timeout, and reallive ends the session on the first `failed` it reads: in that window the host is
    already dead (powerrules refuses Enable on `failed`) and the text says the stop is under way; it says `why` alone only once it is taken."""
    with _driving(tmp_path, monkeypatch) as s:
        assert isinstance(s.machine, RtMachine)
        machine, release = s.machine, threading.Event()
        power = machine.power

        def held_stop(action: str, leg: int | None = None) -> None:
            if action == "stop":
                release.wait(10.0)
            power(action, leg)

        monkeypatch.setattr(machine, "power", held_stop)
        monkeypatch.setattr(s.runner, "mirror_host", _raise(ZeroDivisionError("a bug in the sync loop")))
        why = "ZeroDivisionError: a bug in the sync loop"
        wait_until(lambda: s.runner.failed is not None, 5.0, "the sync loop's death", clock=s.clock)
        assert s.runner.failed == f"{why} (telling the drives to stop)", s.runner.failed
        release.set()
        _dies_with_row_and_stop(s, why)


def test_an_unexpected_error_from_the_host_death_stop_still_ends_with_a_stop_failed_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The death handler always finishes: a stop that fails with a type RtMachine.power is not expected to raise (a bug on that path) is
    still the stop_failed row, with its type, and `failed` leaves the under-way text."""
    with _driving(tmp_path, monkeypatch) as s:
        assert isinstance(s.machine, RtMachine)
        power = s.machine.power

        def broken_stop(action: str, leg: int | None = None) -> None:
            if action == "stop":
                raise OSError("a bug on the stop path")
            power(action, leg)

        monkeypatch.setattr(s.machine, "power", broken_stop)
        monkeypatch.setattr(s.runner, "mirror_host", _raise(ZeroDivisionError("a bug in the sync loop")))
        wait_until(lambda: _host_stop_rows(s), 10.0, "the host's stop_failed row", clock=s.clock)
        why = "ZeroDivisionError: a bug in the sync loop"
        assert [r.get("why") for r in s.log.events("host_died")] == [why]
        [unsent] = _host_stop_rows(s)
        assert "OSError: a bug on the stop path" in unsent and "host-quiet hold is the backstop" in unsent, unsent
        assert s.runner.failed == f"{why} ({unsent})", s.runner.failed


def test_a_guard_trip_is_the_trip_s_fault_state_not_a_host_death(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A guard trip stops the drives and faults the session, and the hub keeps serving (the trip's own fault state): it is not the host's
    death. After the daemon's jump guard trips, no host_died row, `failed` stays None, and the sync loop keeps beating (the doubt seam and
    an autonomous recovery need it). The trip is tests/rtstub.py trip_jump_guard."""
    with _driving(tmp_path, monkeypatch) as s:
        assert isinstance(s.machine, RtMachine)
        client = s.machine.client
        assert client is not None
        trip_jump_guard(client)
        wait_until(lambda: s.runner.tripped is not None, 10.0, "the daemon's trip", clock=s.clock)
        beat = s.runner.beat_at
        wait_until(
            lambda: (s.runner.beat_at or 0.0) > (beat or 0.0),
            5.0,
            "the sync loop's next beat after the trip",
            clock=s.clock,
        )
        s.clock.sleep(1.0)
        assert s.log.events("host_died") == [] and s.runner.failed is None, (s.log.events("host_died"), s.runner.failed)
        beat = s.runner.beat_at
        wait_until(
            lambda: (s.runner.beat_at or 0.0) > (beat or 0.0),
            5.0,
            "the sync loop still beating 1 s after the trip",
            clock=s.clock,
        )


def test_a_machine_whose_daemon_died_is_never_opened_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """#1507: a new daemon counts relabels from 0, so a count the keeper holds could come back and a relabel be followed. After the
    daemon's death the hub ends the session (tests/test_real_server.py `test_a_host_that_died_is_not_rebuilt_by_the_next_page`) and the
    process restarts with a new machine; the dead one refuses a second open."""
    with _driving(tmp_path, monkeypatch) as s:
        m = s.machine
        assert isinstance(m, RtMachine)
        [daemon] = [c for c in psutil.Process().children(recursive=True) if _runs(c, m.binary.path)]
        daemon.kill()
        wait_until(lambda: s.runner.failed is not None, 10.0, "the host's death", clock=s.clock)
    with pytest.raises(LinkError, match="opens once"):
        m.open()
