"""host/rtclient: the daemon's raw link log (#1319). The daemon writes the link's bytes under `--raw-base`; each segment's anchor
(`raw_segment`) becomes the `clock` line `wall_time` maps that segment's link times by; a silent raw log is logged; and an EventLog
whose raw log the daemon writes starts no Python writer beside it."""

import time
from pathlib import Path

import pytest

from host.base.clock import Clock
from host.base.eventlog import EventLog, wall_time
from host.base.linkvocab import LinkError
from host.link.calmodel import IDENTITY
from host.rtclient import conn
from tests.rtstub import rt_machine

# The daemon's stderr pump runs in a thread against the fake proc below: its death must fail
# these tests, not pass under a warning (#1683).
pytestmark = pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")


def _machine():
    clk = Clock(1.0)
    log = EventLog(clock=clk)
    return log, rt_machine(IDENTITY, clock=clk, log=log)


def test_a_raw_segment_anchor_is_the_clock_line_wall_time_maps_by():
    log, m = _machine()
    m.handle_event({"event": "raw_segment", "segment": 0, "t": 2.5, "wall": 1.7e9, "mono": 100.0, "scale": 2.0})
    [clock] = log.events("clock")
    assert (clock["link_t"], clock["wall"], clock["mono"], clock["scale"], clock["segment"]) == (
        2.5,
        1.7e9,
        100.0,
        2.0,
        0,
    )
    # 3 link seconds past the anchor at scale 2 are 1.5 wall seconds past its wall clock
    assert wall_time(log.events(), 5.5, raw=True) == pytest.approx(1.7e9 + 1.5)


@pytest.mark.parametrize("scale", [1.0, 4.0])
def test_the_logs_own_rows_are_dated_by_the_logs_clock_not_by_the_daemons(scale: float):
    """#1892: the hub's link time started 2.2 s before the daemon's, and every row came out 2.2 s late."""
    clock = Clock(scale)
    log = EventLog(None, clock)
    m = rt_machine(IDENTITY, clock=clock, log=log)
    ahead = 2.2
    anchored = time.monotonic() - 0.5  # the segment opened before this client connected: its anchor comes late
    seen = log.add("state", state="on")["t"]
    anchor = {"segment": 0, "t": seen - ahead - 0.5 * scale, "wall": 1.7e9, "mono": anchored, "scale": scale}
    m.handle_event({"event": "raw_segment", **anchor})
    assert wall_time(log.events(), seen) == pytest.approx(1.7e9 + 0.5, abs=0.05)
    assert wall_time(log.events(), seen - ahead, raw=True) == pytest.approx(1.7e9 + 0.5, abs=1e-5)


def test_an_anchor_the_daemon_could_not_time_is_logged_not_guessed():
    log, m = _machine()
    m.handle_event({"event": "raw_segment", "segment": 3, "t": None, "wall": 1.7e9, "mono": 9.0, "scale": None})
    assert log.events("clock") == []
    [e] = log.events("raw_segment_untimed")
    assert (e["segment"], e["missing"]) == (3, ["t", "scale"])
    assert wall_time(log.events(), 4.0) is None


@pytest.mark.parametrize("unknown", ["t", "wall", "mono", "scale"])
def test_an_anchor_with_any_field_unmeasured_is_no_clock_line_and_does_not_end_the_reader(unknown: str):
    log, m = _machine()
    anchor = {"t": 2.5, "wall": 1.7e9, "mono": 100.0, "scale": 1.0, unknown: None}
    m.handle_event({"event": "raw_segment", "segment": 3, **anchor})  # raised here, it would close the daemon's client
    assert log.events("clock") == []
    assert [(e["segment"], e["missing"]) for e in log.events("raw_segment_untimed")] == [(3, [unknown])]


def test_a_time_is_mapped_by_the_segment_it_falls_in_on_either_clock():
    """The wall clock was set 60 s on between the two segments, and the hub's clock runs 2 s ahead of the daemon's at twice wall speed."""
    lines = [
        {"kind": "clock", "t": 2.0, "link_t": 0.0, "wall": 1000.0, "scale": 2.0},
        {"kind": "clock", "t": 102.0, "link_t": 100.0, "wall": 1110.0, "scale": 2.0},
    ]
    assert [wall_time(lines, t) for t in (0.0, 12.0, 101.0, 102.0, 112.0)] == [999.0, 1005.0, 1049.5, 1110.0, 1115.0]
    assert [wall_time(lines, t, raw=True) for t in (0.0, 10.0, 101.0)] == [1000.0, 1005.0, 1110.5]


def test_a_log_from_before_its_lines_had_link_t_still_dates_its_raw_records():
    lines = [{"kind": "clock", "t": 5.0, "wall": 1000.0, "scale": 1.0}]
    assert wall_time(lines, 8.0, raw=True) == wall_time(lines, 8.0) == 1003.0


def test_a_silent_raw_log_and_its_return_are_logged():
    log, m = _machine()
    m.handle_event({"event": "raw_silent", "for_s": 61.25})
    m.handle_event({"event": "raw_resumed"})
    [silent] = log.events("raw_silent")
    assert silent["for_s"] == 61.25
    assert len(log.events("raw_resumed")) == 1
    assert log.events("rt_event_unknown") == []


def test_records_the_raw_log_dropped_and_a_log_that_stopped_are_logged_with_their_reason():
    log, m = _machine()
    m.handle_event({"event": "raw_dropped", "dropped": 12})
    m.handle_event(
        {"event": "raw_failed", "errors": 1, "dropped": 40, "reason": "No space left on device (os error 28)"}
    )
    [dropped] = log.events("raw_dropped")
    assert dropped["dropped"] == 12
    [failed] = log.events("raw_failed")
    assert (failed["errors"], failed["dropped"], failed["reason"]) == (1, 40, "No space left on device (os error 28)")
    assert log.events("rt_event_unknown") == []


def test_a_raw_event_this_host_does_not_know_is_logged_not_dropped():
    log, m = _machine()
    m.handle_event({"event": "raw_from_the_future", "x": 1})
    assert log.events("rt_event_unknown"), "an unknown raw_ event vanished"


def test_a_raw_log_the_daemon_writes_has_no_python_writer(tmp_path: Path):
    path = tmp_path / "link.jsonl"
    log = EventLog(path, Clock(1.0), raw=True, raw_by_daemon=True)
    try:
        assert log.raw is None
        assert log.raw_base == f"{path}.raw"
        assert not Path(f"{path}.raw.0.part").exists()
    finally:
        log.close()


def test_without_the_daemon_the_python_writer_keeps_the_raw_log(tmp_path: Path):
    path = tmp_path / "link.jsonl"
    log = EventLog(path, Clock(1.0), raw=True)
    try:
        assert log.raw is not None
        assert log.raw_base is None
    finally:
        log.close()


def _open_and_capture_command(monkeypatch: pytest.MonkeyPatch, binary: Path, log: EventLog | None) -> list[str]:
    """Opens a machine whose daemon exits at once, so open() stops after the command line is built; returns that command line."""
    cmds: list[list[str]] = []

    class _Exited:
        # A real Popen always carries the attribute (the pipe here, None when stderr is not piped);
        # conn._pump_stderr reads it unguarded, so the double carries it too.
        stderr = None

        def poll(self) -> int:
            return 1

    def popen(cmd, **_kw):
        cmds.append(list(cmd))
        return _Exited()

    monkeypatch.setattr(conn.subprocess, "Popen", popen)
    m = rt_machine(IDENTITY, clock=Clock(1.0), log=log, binary=binary)
    with pytest.raises(LinkError):
        m.open()
    [cmd] = cmds
    return cmd


def test_open_hands_the_daemon_the_raw_base_of_its_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    binary = tmp_path / "sp2-daemon"
    binary.write_bytes(b"")
    path = tmp_path / "link.jsonl"
    log = EventLog(path, Clock(1.0), raw=True, raw_by_daemon=True)
    cmd = _open_and_capture_command(monkeypatch, binary, log)
    assert cmd[cmd.index("--raw-base") + 1] == f"{path}.raw"


def test_open_passes_no_raw_base_when_the_session_keeps_no_raw_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    binary = tmp_path / "sp2-daemon"
    binary.write_bytes(b"")
    cmd = _open_and_capture_command(monkeypatch, binary, None)
    assert "--raw-base" not in cmd
