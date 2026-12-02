"""#198: a power enable admitted before a Stop, queued in the gap between its admission and its queue put, is refused at dequeue and never
runs after that Stop (the dequeue compares the command's admission epoch with the current one, not the epoch read before the get)."""

import threading
from types import SimpleNamespace

from host.served import realcmd
from tests.livestub import real_live, session_stub, stops_for


def test_an_enable_admitted_before_a_stop_is_refused_at_dequeue_and_never_runs(monkeypatch):
    monkeypatch.setattr(realcmd, "admit", lambda live, msg, page: True)  # admission's lease and device checks: not under test here
    session = session_stub(host=SimpleNamespace(trim_frozen=False), machine=SimpleNamespace(status=lambda: SimpleNamespace(state="stopped")))
    live = real_live(session, lambda m: None, lease=SimpleNamespace(holder=1))
    live.vision = None
    order: list = []
    answers: list = []
    live.stops = stops_for(live, run=lambda msg: order.append("stop applied") or None, start=lambda fn: fn())
    live._out = lambda m: answers.append(m)

    enable = {"type": "power", "action": "enable"}
    stop = {"type": "power", "action": "stop"}
    real_put = live.inbox.put
    fired: list = []

    def put(page, msg):  # the enable is admitted (epoch 0); a Stop arrives before its queue put is made
        if msg is enable and not fired:
            fired.append(1)
            live.command(stop, 2)
        return real_put(page, msg)

    monkeypatch.setattr(live.inbox, "put", put)

    def run(page, msg, epoch=None):  # the command thread: records what it ran, then ends the loop
        order.append(msg.get("action"))
        live._stop.set()
        return None

    monkeypatch.setattr(live, "_run", run)
    assert live.command(enable, 1) is True
    threading.Timer(0.5, live._stop.set).start()  # (the refused enable runs nothing: the loop ends by the timer)
    live._commands()
    assert "enable" not in order, f"an enable admitted before a Stop ran: {order}"
    assert any(a.get("type") == "refused" and a.get("re") == "power" and "Stop came" in a.get("message", "") for a in answers), answers
