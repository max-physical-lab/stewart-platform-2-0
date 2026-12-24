"""A recovery trajectory is marked and never started on evidence lost in loading."""

import time

from host.served.realmove import Go
from host.served.rtrun import RtRunner
from tests.livestub import host_stub, live_stub, resting_machine, session_stub, stops_for
from tests.manualclock import ManualClock


class Client:
    connected = True

    def __init__(self, invalidate=False):
        self.calls = []
        self.invalidate = invalidate
        self.valid = True

    def load_trajectory(self, *args, **kwargs):
        self.calls.append(("load", kwargs))
        if self.invalidate:
            self.valid = False

    def rpc(self, name, params=None, **kwargs):
        self.calls.append((name, params))

    def begin_rpc(self, name, params=None, **kwargs):
        self.calls.append((name, params))
        return _Ticket()


class _Ticket:
    def wait(self):
        return "ok"


class Plan:
    T = 0.0

    def __call__(self, t):
        return [0.0] * 6


def runner(client):
    mode = Go(Plan())
    mode.recovery_epoch = 4
    mode.recovery_check = lambda: None if client.valid else "lost"
    mode.recovery_deadline = lambda: time.monotonic() + 0.2
    host = host_stub(power="on", mode=mode, measured=lambda: [0.0] * 6)
    machine = resting_machine(client=client, resume_motion=lambda cone=None: None, turns_proven=True, turns_epoch=4)
    r = RtRunner(host, machine, ManualClock(), rate=200)
    return r, mode


def test_marked_start_uses_expiring_daemon_authorization():
    client = Client()
    r, mode = runner(client)
    r.forward_mode()
    assert client.calls[0] == ("load", {"recovery": True})
    assert client.calls[1][0] == "start_recovery"
    assert client.calls[1][1]["traj_id"] == 1


def test_frozen_recovery_is_forwarded_once_stop_is_no_longer_pending():
    client = Client()
    r, mode = runner(client)
    session = session_stub(host=r.host, runner=r)
    live = live_stub(session=session)
    live.stops = stops_for(live)
    live.stops.bind(session)
    live.stops.take_token()
    r.host.trim_frozen = True
    r.forward_mode()
    assert client.calls == []
    live.stops.give_token()
    assert r.host.trim_frozen and r.host.mode is mode
    r.forward_mode()
    assert [name for name, _ in client.calls] == ["load", "start_recovery"]
    live.stops.take_token()
    r.forward_mode()
    assert [name for name, _ in client.calls] == ["load", "start_recovery"]
    live.stops.give_token()


def test_loss_during_load_prevents_start():
    client = Client(invalidate=True)
    r, mode = runner(client)
    r.forward_mode()
    assert [name for name, _ in client.calls] == ["load"]
    assert r.host.mode is not mode


def test_invalid_before_forwarding_does_not_load_or_start():
    client = Client()
    client.valid = False
    r, mode = runner(client)
    r.forward_mode()
    assert client.calls == []


def test_evidence_lost_during_start_abandons_even_after_ack():
    client = Client()
    original = client.begin_rpc

    def delayed_start(name, params=None, **kwargs):
        ticket = original(name, params, **kwargs)
        if name == "start_recovery":
            client.valid = False
        return ticket

    client.begin_rpc = delayed_start
    r, mode = runner(client)
    r.forward_mode()
    assert r.host.mode is not mode
