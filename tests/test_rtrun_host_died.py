"""#1303 (log:host_died): on sp2-daemon, a host sync loop that ends for any reason other than a stop writes `host_died` with why it died and
tells the drives to stop, as the Python runner did (host/served/realrun.py `_died`; its link reader's death raised into it). `runner.failed`
then means what host/served/reallive.py reads it as: the host died and its drives were told stop. A real daemon on the emulated G474."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import psutil
import pytest

from host.rtclient.conn import RtError
from host.rtclient.machine import RtMachine
from host.served.realsession import Session
from host.served.rtrun import RtRunner
from host.session import machsel
from tests.emufix import SCALE, powered
from tests.rtstub import sp2_daemon_binary
from tests.waiting import wait_until


@contextmanager
def _driving(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    monkeypatch.setenv("SP2_RTCORE", "1")
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    sp2_daemon_binary()
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), prepare=False)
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
    assert runner.failed == why, runner.failed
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
        daemon.kill()
        wait_until(lambda: _host_stop_rows(s), 10.0, "the host's stop_failed row", clock=s.clock)
        [died] = [r.get("why") for r in s.log.events("host_died")]
        assert str(died).startswith("RuntimeError: sp2-daemon exited unexpectedly"), died
        [unsent] = _host_stop_rows(s)
        assert "did not reach sp2-daemon" in unsent and "host-quiet hold is the backstop" in unsent, unsent
        assert s.runner.failed == f"{died} ({unsent})", s.runner.failed
