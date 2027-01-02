"""#777 busy-runner Stops (split from tests/test_stopnote.py by responsibility): a Stop whose host hold
cannot land while the runner's lock is held must not report success first, and the freeze its run
sends in its finally still reaches the daemon (#1678)."""

import threading

from host.link import stopnote
from host.session import powerverb
from hwc.serve.machine.modes import Follow, Hold
from tests.livestub import host_stub, live_stub, session_stub, stops_for


def test_busy_runner_stop_cannot_report_success_before_host_hold():
    sent, board_answered, done = threading.Event(), threading.Event(), threading.Event()
    host = host_stub(power="on")
    host.mode = Follow(lambda t: [0.0] * 6, 1.0)
    session = session_stub(host=host)
    live = live_stub(session=session)
    errors = []

    def send(action, leg=None):
        sent.set()
        stopnote.defer_confirmation(lambda: board_answered.set(), lambda: None)

    session.drive_power = send
    live.stops = stops_for(live, run=lambda msg: powerverb.power(live, msg))
    live.stops.bind(session)
    actions = session.runner.machine.client.sent
    msg = {"type": "power", "action": "stop", stopnote.BY: stopnote.client("agent", "alice")}
    assert live.stops.admit(1, "power.stop", True, msg, frozenset()) is None

    def run():
        try:
            live.stops.run_stop(msg)
        except Exception as exc:
            errors.append(exc)
        finally:
            done.set()

    with session.runner.lock:
        thread = threading.Thread(target=run)
        thread.start()
        assert sent.wait(2) and board_answered.wait(2)
        assert not done.wait(0.05), "Stop reported success while the host Hold was blocked"
        assert live.stops.pending()  # (no FreezeTrim yet: the run has not returned)
        session.runner.orders.step()
        assert actions == [], "the old Follow must not forward while Stop is pending"
    assert done.wait(2)
    thread.join(2)
    assert errors == [] and isinstance(host.mode, Hold) and not live.stops.pending()
    assert host.trim_frozen and "freeze_trim" in actions  # (the run's FreezeTrim, acknowledged and mirrored)


def test_busy_runner_stop_timeout_leaves_background_hold_protected(monkeypatch):
    monkeypatch.setattr(stopnote, "CONFIRM_TIMEOUT_S", 0.35)
    sent, board_answered, done = threading.Event(), threading.Event(), threading.Event()
    host = host_stub(power="on")
    host.mode = Follow(lambda t: [0.0] * 6, 1.0)
    session = session_stub(host=host)
    live = live_stub(session=session)
    errors = []

    def send(action, leg=None):
        sent.set()
        stopnote.defer_confirmation(lambda: board_answered.set(), lambda: None)

    session.drive_power = send
    live.stops = stops_for(live, run=lambda msg: powerverb.power(live, msg))
    actions = session.runner.machine.client.sent
    msg = {"type": "power", "action": "stop", stopnote.BY: stopnote.client("agent", "alice")}
    assert live.stops.admit(1, "power.stop", True, msg, frozenset({"move"})) is None

    def run():
        try:
            live.stops.run_stop(msg)
        except Exception as exc:
            errors.append(exc)
        finally:
            done.set()

    with session.runner.lock:
        thread = threading.Thread(target=run)
        thread.start()
        assert sent.wait(2) and board_answered.wait(2) and done.wait(2)
        assert (
            len(errors) == 1
            and "board accepted Stop" in str(errors[0])
            and "Hold is not yet confirmed" in str(errors[0])
        )
        assert (
            host.trim_frozen and live.stops.pending()
        )  # (the timed-out run still sent its FreezeTrim in run_stop's finally)
        assert "freeze_trim" in actions
        assert live.stops.admit(2, "move", False, {"type": "move"}, frozenset({"move"})) is not None
    thread.join(2)
    for _ in range(200):
        if not live.stops.pending():
            break
        threading.Event().wait(0.01)
    assert not live.stops.pending() and isinstance(host.mode, Hold)


def test_busy_runner_preserves_board_refusal_and_pending_hold():
    done = threading.Event()
    host = host_stub(power="on")
    host.mode = Follow(lambda t: [0.0] * 6, 1.0)
    session = session_stub(host=host)
    live = live_stub(session=session)
    errors = []

    def send(action, leg=None):
        def finish():
            raise ValueError("board refused this Stop")

        stopnote.defer_confirmation(finish, lambda: None)

    session.drive_power = send
    live.stops = stops_for(live, run=lambda msg: powerverb.power(live, msg))
    actions = session.runner.machine.client.sent
    msg = {"type": "power", "action": "stop", stopnote.BY: stopnote.client("agent", "alice")}
    assert live.stops.admit(1, "power.stop", True, msg, frozenset()) is None

    def run():
        try:
            live.stops.run_stop(msg)
        except Exception as exc:
            errors.append(exc)
        finally:
            done.set()

    with session.runner.lock:
        thread = threading.Thread(target=run)
        thread.start()
        assert done.wait(2)
        assert len(errors) == 1 and str(errors[0]) == "board refused this Stop"
        assert (
            host.trim_frozen and live.stops.pending()
        )  # (a refused run still sends its FreezeTrim in run_stop's finally)
        assert "freeze_trim" in actions
    thread.join(2)
    for _ in range(200):
        if not live.stops.pending():
            break
        threading.Event().wait(0.01)
    assert not live.stops.pending() and isinstance(host.mode, Hold)
