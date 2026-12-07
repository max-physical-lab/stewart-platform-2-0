"""host/served/realscripts.py `ask`: a certification call (a Go's, Balance's way home) that never answers is cut at its bound and its stuck worker restarted. A routine's
Run certifies nothing (it was compiled: host/routines/compiled.py), so a Stop or a leader that leaves can no longer fall between a Run's certification and
its install; `drive`'s own guard (host/served/reallive.py) is pinned by tests/test_real_stop_epoch.py and tests/test_real_modes_emu.py."""

import threading

import pytest

from host.served import realscripts


def test_a_certification_past_its_limit_is_cancelled_and_its_stuck_worker_restarted(monkeypatch):
    """host/served/realscripts.py `ask`: the next Go or Balance start does not queue behind a call that never answers (host/safety/certify.py's own rule for a way out)."""
    from host.safety import certify
    from host.base.worker import CallFuture

    class Stuck:
        def __init__(self):
            self.f, self.cancelled, self.restarted = None, [], threading.Event()
            self.running = 1

        def call(self, name, *args, progress=None):
            self.f = CallFuture()
            self.f.id = 1
            return self.f

        def cancel(self, f):
            self.cancelled.append(f)

        def restart(self):
            self.restarted.set()

    monkeypatch.setattr(realscripts, "LIMIT", 0.05)  # (the bound the call reads)
    monkeypatch.setattr(certify, "GRACE", 0.05)
    w = Stuck()
    with pytest.raises(ValueError, match="not certified"):
        realscripts.ask(w, "plan_home", [0, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0], 800.0, {})
    assert w.cancelled == [w.f] and w.restarted.wait(2)
