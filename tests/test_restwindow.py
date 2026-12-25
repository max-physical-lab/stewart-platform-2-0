"""host/calrun/restwindow.py: the plate IMU's still window is refused, never guessed. The stream's gate and the stillness across the window (#541) are the
window's (a stream that is running is listened to, not refused: tests/test_imu_stream_share.py)."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import restwindow
from host.machine import espaux
from tests.livestub import live_stub


def plate(monkeypatch, q_reported):
    """A live whose session reads `q_reported`."""
    status = SimpleNamespace(q=np.asarray(q_reported, float), state="stopped", fault="")
    machine = SimpleNamespace(status=lambda: status, link=None)
    session = SimpleNamespace(machine=machine, calib=SimpleNamespace(zero_error=np.zeros(6)))
    monkeypatch.setattr(espaux, "streaming", lambda m: False)
    monkeypatch.setattr(espaux, "stream_gate", lambda m: None)
    return live_stub(session=session), status


def test_a_window_refused_while_a_recording_holds_the_stream_gate(monkeypatch):
    """#541: a recording's start holds the stream's gate; the window waits for no one and reads nothing."""
    q = np.zeros(6)
    live, status = plate(monkeypatch, q)
    gate = threading.Lock()
    monkeypatch.setattr(espaux, "stream_gate", lambda m: gate)
    gate.acquire()
    assert restwindow.still_read(live.session, status, lambda between: "x") == "stream"
    gate.release()
    got = restwindow.still_read(live.session, status, lambda between: "x")
    assert isinstance(got, tuple) and got[0] == "x" and np.allclose(got[1], q)  # (the read, and the pose after it)
    assert gate.acquire(blocking=False)  # (taken for the read, given back after)
    gate.release()


def test_a_move_and_back_inside_the_window_is_seen_at_the_reads_between(monkeypatch):
    """#541: the window's two ends agree, a read between them does not: the plate moved."""
    q = np.zeros(6)
    live, status = plate(monkeypatch, q)

    def read(between):
        status.q = q + np.radians(1.0)
        between()  # (a read between: away)
        status.q = q  # (back before the window ends)
        return "x"

    assert restwindow.still_read(live.session, status, read) == "moved"


def test_a_g474_with_no_esp_behind_it_is_no_window_not_an_error(monkeypatch):
    """#1295: a G474 with no ESP on its USART3 (the emulator's crude plant; a firmware without the link) refuses the first line in its own words
    (espaux.NO_ESP). That gives the diagnostic the same "no ESP" as a missing link. Any other refusal still raises.
    The stream's gate is given back either way."""
    q = np.zeros(6)
    live, status = plate(monkeypatch, q)
    gate = threading.Lock()
    monkeypatch.setattr(espaux, "stream_gate", lambda m: gate)

    def refused(error: type[ValueError], words: str):
        def read(between):
            raise error(f"esp: {words}")

        return read

    assert restwindow.still_read(live.session, status, refused(espaux.NoEsp, espaux.NO_ESP)) == "no ESP"
    assert gate.acquire(blocking=False)
    gate.release()
    with pytest.raises(ValueError, match=espaux.FULL):
        restwindow.still_read(live.session, status, refused(espaux.Full, f"the ESP link's {espaux.FULL}"))
    assert gate.acquire(blocking=False)
    gate.release()
