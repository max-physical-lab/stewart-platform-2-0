"""The REAL path's seams as they are today (#1346 step 1: characterization, no behaviour change).

Each test pins current behaviour. A later change flips exactly the test named for it:
- test_real_runner_choice_per_route: A2 (a REAL start refuses a runner that is not rtcore).
- test_open_refuses_without_telemetry_after_the_three_second_wait: B3 (open() fails explicitly).
- test_host_silence_and_health_are_none_and_empty_on_a_fresh_machine: A3 keeps this API (None and [] are "not measured"); the frame says so (tests/test_rtclient_health.py).
- test_loop_stats_window_is_the_summary_and_mark_changes_nothing: B1 (remove the shim, label the stats honestly).
"""

import hashlib
from typing import Any, cast

import pytest

import host.rtclient.machine as machine_mod
from host.base.clock import Clock
from host.base.linkvocab import LinkError
from host.link.calmodel import IDENTITY
from host.base.eventlog import EventLog
from host.rtclient import env as rtenv
from host.rtclient.machine import RtMachine
from host.rtclient.protocol import PROTOCOL, Telemetry
from host.served.rtrun import RtRunner
from tests.livestub import host_stub
from tests.machinestub import MachineStub
from tests.manualclock import ManualClock
from tests.rtstub import rt_machine


def test_real_runner_choice_per_route(monkeypatch, tmp_path):
    monkeypatch.delenv("SP2_RTCORE", raising=False)
    monkeypatch.setenv("SP2_DAEMON_BIN", str(tmp_path / "sp2-daemon-none"))
    # route b: unset and no daemon file on a real hub -> the Python runner (a WARNING only)
    assert rtenv.runner("real") == ("python", None)
    # route a: SP2_RTCORE=0 -> the Python runner by choice
    monkeypatch.setenv("SP2_RTCORE", "0")
    assert rtenv.runner("real") == ("python", None)
    # SP2_RTCORE=1 names a daemon that is not there: it has no key (the file name is never evidence of one, #1383)
    monkeypatch.setenv("SP2_RTCORE", "1")
    assert rtenv.runner("real") == ("rtcore-missing", None)
    # the daemon is there: rtcore on a real hub, with the choice or without it
    present = tmp_path / "sp2-daemon-abc"
    present.write_bytes(b"")
    monkeypatch.setenv("SP2_DAEMON_BIN", str(present))
    # no stamp vouches for these bytes: no key, whatever the file is called
    assert rtenv.runner("real") == ("rtcore", None)
    # the stamp deploy/build-rtcore.sh writes beside a binary: its key and the sha256 of its bytes
    stamp = present.with_name(present.name + ".stamp")
    stamp.write_text(f"abc {hashlib.sha256(b'').hexdigest()}\n")
    assert rtenv.runner("real") == ("rtcore", "abc")
    monkeypatch.delenv("SP2_RTCORE")
    assert rtenv.runner("real") == ("rtcore", "abc")
    # a simulated hub runs Python unless the choice names rtcore
    assert rtenv.runner("sim") == ("python", None)


class _FakeProc:
    """A daemon process that is running and sends nothing (the test starts no daemon)."""

    sock_path = "/nonexistent/sp2-daemon.sock"

    def __init__(self, *args, **kwargs):
        pass

    def poll(self):
        return None

    def close(self):
        pass


class _FakeClient:
    """An IPC client that connects, answers the ping, and never sends telemetry."""

    rx_error = None
    connected = True

    def __init__(self, *args, **kwargs):
        pass

    def rpc(self, *args, **kwargs):
        return f"pong {PROTOCOL}"

    def latest_telemetry(self):
        return None

    def close(self, *args, **kwargs):
        pass


def _machine() -> RtMachine:
    clk = Clock()
    return rt_machine(IDENTITY, clock=clk, log=EventLog(clock=clk))


def test_open_refuses_without_telemetry_after_the_three_second_wait(monkeypatch):
    monkeypatch.setattr(machine_mod, "RtDaemonProcess", _FakeProc)
    monkeypatch.setattr(machine_mod, "RtClient", _FakeClient)
    m = _machine()
    with pytest.raises(
        LinkError, match="no telemetry"
    ):  # the loop ends at its 3 s deadline with no snapshot: a refusal
        m.open()
    assert m.client is None  # the failed open closed the client and the process it had started


def test_host_silence_and_health_are_none_and_empty_on_a_fresh_machine():
    m = _machine()
    assert m.host_silence() is None
    assert m.health() == []


def _telemetry(p50: float, p99: float, max_ms: float) -> Telemetry:
    return Telemetry(
        t_s=0.0,
        state="off",
        board_state=None,
        mode_kind="",
        qok=0,
        flags=0,
        drives=(),
        pose=(),
        q_cmd=(),
        q_read=(),
        theta_s=0.0,
        jitter_p50_ms=p50,
        jitter_p99_ms=p99,
        jitter_max_ms=max_ms,
        ticks=0,
        overruns=0,
        trips=0,
        cfg=0,
        t_read=(),
        board_now_s=float("nan"),
        board_off_s=float("nan"),
        link_s=float("nan"),
        relabels=(0,) * 6,
    )


def test_loop_stats_window_is_the_summary_and_mark_changes_nothing():
    stats = RtRunner(host_stub(), cast(Any, MachineStub()), ManualClock(), rate=200.0).period
    stats.update(_telemetry(1.0, 2.0, 3.0))
    before = stats.summary()
    assert before == {"p50_ms": 1.0, "p99_ms": 2.0, "max_ms": 3.0, "rate_hz": 200.0}
    stats.mark()
    assert stats.summary() == before
    assert stats.window() == before
