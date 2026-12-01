"""host/stopthread.join: a stop waits for its thread a bounded time and says so when the thread still runs (the caller then keeps what the
thread uses open); a thread that never ran, or has ended, is a no-op."""

import threading

from host.base import stopthread


def test_a_thread_that_is_not_running_is_joined_at_once():
    assert stopthread.join(threading.Thread(target=lambda: None), "idle") is True


def test_a_thread_that_does_not_end_is_reported_not_waited_for_forever(monkeypatch, capsys):
    monkeypatch.setattr(stopthread, "STOP_S", 0.05)
    release = threading.Event()
    t = threading.Thread(target=release.wait, daemon=True)
    t.start()
    try:
        assert stopthread.join(t, "stuck") is False
        assert "stuck: the thread did not stop within 0.05 s" in capsys.readouterr().err
    finally:
        release.set()
        t.join(2)
    assert stopthread.join(t, "stuck") is True
