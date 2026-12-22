"""#777: who stopped the machine is recorded where every POWER is written, and frame.board says it while the machine is stopped."""

from host.link import stopnote
from host.session import powerverb
from host.session.host import Follow, Hold
from host.served.realstops import StopQueue
from tests.livestub import double_live, host_stub, live_stub, session_stub, stops_for
from types import SimpleNamespace
import threading
from tests.realws import emu_server, run
from tests.test_fault_matrix_emu import client, settled, status
from tests.machinestub import MachineStub

STOPPED = {"state": "stopped", "why": None, "legs": []}


class Machine(MachineStub):
    def __init__(self, last):
        super().__init__()
        self.link = type("Link", (), {"stopped": last})()


def test_the_first_stop_since_the_machine_was_driven_is_the_one_recorded():
    with stopnote.author(stopnote.client("agent", "alice")):
        last = stopnote.written(None, "stop", 12.0)
    with stopnote.author(stopnote.client("gui", None)):
        assert stopnote.written(last, "stop", 13.0) is last  # (already stopped: the second press did not do it)
    assert stopnote.written(last, "release", 14.0) is last
    for action in ("enable", "clear"):
        assert stopnote.written(last, action, 15.0) is None, action
    said = stopnote.noted(STOPPED, Machine(last))
    assert (said["cause"], said["why"]) == ("agent", "stopped by an agent 'alice' (power stop) at t=12.0 s")


def test_a_stop_nobody_claimed_is_the_hosts_own():
    last = stopnote.written(None, "stop", 1.0)
    assert last is not None and (last.cause, last.by) == stopnote.HOST and last.cause == "host"
    assert stopnote.client("gui", None) == ("playground", "the playground (power stop)")


def test_a_daemon_stop_is_who_stopped_the_machine_and_no_host_stop_replaces_it():
    """#1665: a stop sp2-daemon decided itself (its recovery evidence expired) is recorded with the daemon's cause; a later host-written
    stop (a script's own cleanup press) does not replace it as who stopped the machine."""
    last = stopnote.daemon_stop(None, "recovery", "the board accepted it", 398.5, True)
    assert last is not None and (last.cause, last.by) == ("recovery", "sp2-daemon (recovery: the board accepted it)")
    assert stopnote.written(last, "stop", 401.2) is last
    assert stopnote.daemon_stop(last, "trip", "the board accepted it", 399.0, True) is last
    said = stopnote.noted(STOPPED, Machine(last))
    assert (said["cause"], said["why"]) == (
        "recovery",
        "stopped by sp2-daemon (recovery: the board accepted it) at t=398.5 s",
    )


def test_only_a_taken_daemon_stop_counts_and_an_operator_stop_is_the_hosts_to_record():
    assert stopnote.daemon_stop(None, "trip", "the board refused it", 1.0, False) is None
    assert stopnote.daemon_stop(None, "operator", "the board accepted it", 1.0, True) is None


def test_only_a_client_stop_requests_a_board_outcome():
    seen = []
    session = session_stub(
        drive_power=lambda action, leg=None: seen.append((action, stopnote.confirmation_requested()))
    )
    live = live_stub(session=session)
    live.hold_locked = lambda *args, **kwargs: None
    live.hold_after = lambda *args, **kwargs: None
    with stopnote.author(stopnote.client("agent", "alice")):
        powerverb.power(live, {"type": "power", "action": "stop"})
    powerverb.power(live, {"type": "power", "action": "stop"})
    assert seen == [("stop", True), ("stop", False)]
    assert not stopnote.confirmation_requested()


def test_public_stop_hands_over_host_hold_before_waiting_for_delayed_board_reply():
    sent, waiting, release = threading.Event(), threading.Event(), threading.Event()
    host = host_stub()
    old_mode = Follow(lambda t: [0.0] * 6, 1.0)
    host.mode = old_mode
    session = session_stub(host=host)
    live = live_stub(session=session)

    def send(action, leg=None):
        assert action == "stop"
        sent.set()

        def finish():
            waiting.set()
            assert release.wait(5)

        stopnote.defer_confirmation(finish, lambda: None)

    session.drive_power = send
    live.stops = stops_for(live, run=lambda msg: powerverb.power(live, msg))
    live.stops.bind(session)
    msg = {"type": "power", "action": "stop", stopnote.BY: stopnote.client("agent", "alice")}
    assert live.stops.admit(1, "power.stop", True, msg, frozenset()) is None
    assert live.stops.pending() and not host.trim_frozen  # (admission never writes the freeze: the daemon's, #1678)
    thread = threading.Thread(target=live.stops.run_stop, args=(msg,))
    thread.start()
    try:
        assert sent.wait(2) and waiting.wait(2)
        assert isinstance(host.mode, Hold) and host.mode is not old_mode
        assert live.stops.pending()  # (the FreezeTrim goes out only when the run returns, after the board answers)
        actions = []
        session.runner.host = host
        session.runner.machine.client = SimpleNamespace(
            connected=True,
            rpc=lambda cmd, **kwargs: actions.append(cmd),
            send_pose_target=lambda *args: actions.append("target"),
        )
        session.runner.forward_mode()
        assert "target" not in actions
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive() and not live.stops.pending()
    assert host.trim_frozen and "freeze_trim" in actions  # (the run's FreezeTrim, acknowledged and mirrored)


def test_busy_runner_stop_cannot_report_success_before_host_hold():
    sent, board_answered, done = threading.Event(), threading.Event(), threading.Event()
    host = host_stub()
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
    actions = []
    session.runner.host = host
    session.runner.machine.client = SimpleNamespace(
        connected=True,
        rpc=lambda cmd, **kwargs: actions.append(cmd),
        send_pose_target=lambda *args: actions.append("target"),
    )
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
        session.runner.forward_mode()
        assert actions == [], "the old Follow must not forward while Stop is pending"
    assert done.wait(2)
    thread.join(2)
    assert errors == [] and isinstance(host.mode, Hold) and not live.stops.pending()
    assert host.trim_frozen and "freeze_trim" in actions  # (the run's FreezeTrim, acknowledged and mirrored)


def test_busy_runner_stop_timeout_leaves_background_hold_protected(monkeypatch):
    monkeypatch.setattr(stopnote, "CONFIRM_TIMEOUT_S", 0.35)
    sent, board_answered, done = threading.Event(), threading.Event(), threading.Event()
    host = host_stub()
    host.mode = Follow(lambda t: [0.0] * 6, 1.0)
    session = session_stub(host=host)
    live = live_stub(session=session)
    errors = []

    def send(action, leg=None):
        sent.set()
        stopnote.defer_confirmation(lambda: board_answered.set(), lambda: None)

    session.drive_power = send
    live.stops = stops_for(live, run=lambda msg: powerverb.power(live, msg))
    actions = []
    session.runner.host = host
    session.runner.machine.client = SimpleNamespace(
        connected=True,
        rpc=lambda cmd, **kwargs: actions.append(cmd),
        send_pose_target=lambda *args: None,
    )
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
    host = host_stub()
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
    actions = []
    session.runner.host = host
    session.runner.machine.client = SimpleNamespace(
        connected=True,
        rpc=lambda cmd, **kwargs: actions.append(cmd),
        send_pose_target=lambda *args: None,
    )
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


def test_waiting_stop_does_not_borrow_the_running_stops_board_result():
    waiting, release, answered = threading.Event(), threading.Event(), threading.Event()
    host = host_stub()
    session = session_stub(host=host)
    live = live_stub(session=session)
    calls, answers = [], []

    def send(action, leg=None):
        calls.append(action)
        n = len(calls)

        def finish():
            if n == 1:
                waiting.set()
                assert release.wait(5)
            else:
                raise ValueError("second stop refused")

        stopnote.defer_confirmation(finish, lambda: None)

    def answer(page, msg, why):
        answers.append((page, why))
        answered.set()

    def run(msg):
        try:
            powerverb.power(live, msg)
        except ValueError as exc:
            return str(exc)
        return None

    session.drive_power = send
    live.stops = stops_for(live, run=run)
    live.stops.queue = StopQueue(
        live.stops.run_stop, answer, lambda fn: threading.Thread(target=fn, daemon=True).start()
    )
    actions = []
    session.runner.host = host
    session.runner.machine.client = SimpleNamespace(
        connected=True,
        rpc=lambda cmd, **kwargs: actions.append(cmd),
        send_pose_target=lambda *args: None,
    )
    first = {"type": "power", "action": "stop", stopnote.BY: stopnote.client("agent", "one")}
    second = {"type": "power", "action": "stop", stopnote.BY: stopnote.client("agent", "two")}
    assert live.stops.admit(1, "power.stop", True, first, frozenset({"move"})) is None
    live.stops.submit_stop("power.stop", 1, first)
    try:
        assert waiting.wait(2)
        assert isinstance(host.mode, Hold) and live.stops.pending()  # (the FreezeTrim goes out when each run returns)
        assert live.stops.admit(3, "move", False, {"type": "move"}, frozenset({"move"})) is not None
        assert live.stops.admit(2, "power.stop", True, second, frozenset({"move"})) is None
        live.stops.submit_stop("power.stop", 2, second)
        assert calls == ["stop"]
    finally:
        release.set()
    assert answered.wait(5)
    assert calls == ["stop", "stop"]
    assert answers == [(2, "second stop refused")]
    assert (
        actions.count("freeze_trim") == 2 and host.trim_frozen
    )  # (each Stop sent its own FreezeTrim, acked and mirrored)


def test_joined_waiting_stops_keep_each_callers_reply_id():
    running, release, done = threading.Event(), threading.Event(), threading.Event()
    replies, calls = [], []

    def run(msg):
        calls.append(msg["id"])
        if len(calls) == 1:
            running.set()
            assert release.wait(5)
        return None

    def complete(page, msg):
        replies.append((page, msg["id"], msg["ask"]))
        if len(replies) == 3:
            done.set()

    queue = StopQueue(run, lambda *args: None, lambda fn: threading.Thread(target=fn, daemon=True).start(), complete)

    def make(n):
        return {"type": "power", "action": "stop", "id": f"cli-{n}", "ask": n}

    queue.submit("power.stop", 1, make(1))
    try:
        assert running.wait(2)
        queue.submit("power.stop", 2, make(2))
        queue.submit("power.stop", 3, make(3))
    finally:
        release.set()
    assert done.wait(5)
    assert calls == ["cli-1", "cli-2"]
    assert replies == [(1, "cli-1", 1), (2, "cli-2", 2), (3, "cli-3", 3)]


def test_joined_waiting_stop_refusals_keep_each_callers_ask():
    running, release, done = threading.Event(), threading.Event(), threading.Event()
    replies, calls = [], []

    def run(msg):
        calls.append(msg["ask"])
        if len(calls) == 1:
            running.set()
            assert release.wait(5)
            return None
        return "board refused"

    def answer(page, msg, why):
        replies.append((page, msg["ask"], why))
        if len(replies) == 2:
            done.set()

    queue = StopQueue(run, answer, lambda fn: threading.Thread(target=fn, daemon=True).start())
    queue.submit("power.stop", 1, {"ask": 1})
    try:
        assert running.wait(2)
        queue.submit("power.stop", 2, {"ask": 2})
        queue.submit("power.stop", 3, {"ask": 3})
    finally:
        release.set()
    assert done.wait(5)
    assert calls == [1, 2]
    assert replies == [(2, 2, "board refused"), (3, 3, "board refused")]


def test_stop_completion_is_directed_and_keeps_legacy_no_id_silent():
    sent = []
    live = double_live(sent.append)
    live.stop_completed(4, {"type": "power", "action": "stop"})
    assert sent == []
    live.stop_completed(4, {"type": "power", "action": "stop", "ask": 3, "id": "cli-2"})
    assert sent == [{"type": "power", "action": "stop", "to": 4, "ask": 3, "id": "cli-2", "ok": True, "data": {}}]


def test_only_a_stopped_board_says_who():
    last = stopnote.Stop("agent", "x", 1.0)
    for state in ("on", "off", "tripped"):
        board = {"state": state, "why": None, "legs": []}
        assert stopnote.noted(board, Machine(last)) == board, state
    assert (
        stopnote.noted({"state": "no_board", "why": "w", "legs": []}, object())["why"] == "w"
    )  # (no session: no link)
    assert stopnote.noted(STOPPED, Machine(None)) == STOPPED


def test_status_names_the_client_that_pressed_stop_on_the_emulated_machine():
    async def body() -> str:
        async with emu_server(scale=1.0) as (c, _hub, live):
            port = c.port
            assert port is not None
            await settled(port, live.session.clock, 60.0, lambda s: "power enable" in s["next"])
            assert (await client(port, "--who alice power enable"))["ok"]
            assert (await client(port, "--who bob power stop"))["ok"]
            stopped = (await status(port))["stopped"]
            assert stopped["cause"] == "agent", stopped
            return stopped["why"]

    said = run(body(), timeout=300)
    assert said.startswith("stopped by an agent 'bob' (power stop) at t="), said


def test_stop_never_confirms_hold_of_a_replacement_session():
    sent, worker_ready, proceed, done = (threading.Event() for _ in range(4))
    old_host = host_stub()
    old_host.mode = Follow(lambda t: [0.0] * 6, 1.0)
    old = session_stub(host=old_host)
    old.close = lambda stop=True: None
    live = live_stub(session=old)
    errors = []

    def send(action, leg=None):
        sent.set()
        stopnote.defer_confirmation(lambda: None, lambda: None)

    old.drive_power = send
    live.stops = stops_for(live, run=lambda msg: powerverb.power(live, msg))
    live.stops.bind(old)
    guarded = live.end.guarded

    def delay_worker(fn, name):
        def delayed():
            worker_ready.set()
            assert proceed.wait(3)
            fn()

        return guarded(delayed, name)

    live.end.guarded = delay_worker
    msg = {"type": "power", "action": "stop", stopnote.BY: stopnote.client("agent", "alice")}
    assert live.stops.admit(1, "power.stop", True, msg, frozenset({"move"})) is None

    def run():
        try:
            live.stops.run_stop(msg)
        except Exception as exc:
            errors.append(exc)
        finally:
            done.set()

    with old.runner.lock:
        thread = threading.Thread(target=run)
        thread.start()
        try:
            assert sent.wait(2) and worker_ready.wait(2)
            live.demote("offline test")
            new_host = live.session.host
            new_host.mode = Follow(lambda t: [0.0] * 6, 1.0)
            proceed.set()
            assert done.wait(2)
            assert len(errors) == 1 and "session" in str(errors[0]).lower()
            assert isinstance(new_host.mode, Follow), "Stop of the old session must not hold the replacement"
        finally:
            proceed.set()
    thread.join(2)
    assert not thread.is_alive() and not live.stops.pending()


def test_stop_does_not_confirm_a_session_replaced_while_board_reply_waits():
    waiting, answer, done = (threading.Event() for _ in range(3))
    old_host = host_stub()
    old_host.mode = Follow(lambda t: [0.0] * 6, 1.0)
    old = session_stub(host=old_host)
    old.close = lambda stop=True: None
    live = live_stub(session=old)
    errors = []

    def send(action, leg=None):
        def finish():
            waiting.set()
            assert answer.wait(3)

        stopnote.defer_confirmation(finish, lambda: None)

    old.drive_power = send
    live.stops = stops_for(live, run=lambda msg: powerverb.power(live, msg))
    live.stops.bind(old)
    msg = {"type": "power", "action": "stop", stopnote.BY: stopnote.client("agent", "alice")}
    assert live.stops.admit(1, "power.stop", True, msg, frozenset({"move"})) is None

    def run():
        try:
            live.stops.run_stop(msg)
        except Exception as exc:
            errors.append(exc)
        finally:
            done.set()

    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert waiting.wait(2) and isinstance(old_host.mode, Hold)
        live.demote("offline test")
        answer.set()
        assert done.wait(2)
        assert len(errors) == 1 and "session changed" in str(errors[0]).lower()
    finally:
        answer.set()
        thread.join(2)
    assert not thread.is_alive() and not live.stops.pending()


def test_delayed_stop_cleanup_does_not_replace_new_session_mode():
    in_after, release, done = (threading.Event() for _ in range(3))
    old_host = host_stub()
    old_host.mode = Follow(lambda t: [0.0] * 6, 1.0)
    old = session_stub(host=old_host)
    old.close = lambda stop=True: None
    live = live_stub(session=old)
    errors = []
    old.drive_power = lambda action, leg=None: stopnote.defer_confirmation(lambda: None, lambda: None)
    live.stops = stops_for(live, run=lambda msg: powerverb.power(live, msg))
    live.stops.bind(old)
    hold_after = live.hold_after

    def delayed_after(end, why, session=None):
        in_after.set()
        assert release.wait(3)
        hold_after(end, why, session=session)

    live.hold_after = delayed_after
    msg = {"type": "power", "action": "stop", stopnote.BY: stopnote.client("agent", "alice")}
    assert live.stops.admit(1, "power.stop", True, msg, frozenset({"move"})) is None

    def run():
        try:
            live.stops.run_stop(msg)
        except Exception as exc:
            errors.append(exc)
        finally:
            done.set()

    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert in_after.wait(2) and isinstance(old_host.mode, Hold)
        live.demote("offline test")
        new_host = live.session.host
        new_host.mode = Follow(lambda t: [0.0] * 6, 1.0)
        release.set()
        assert done.wait(2)
        assert len(errors) == 1 and "session changed" in str(errors[0]).lower()
        assert isinstance(new_host.mode, Follow)
    finally:
        release.set()
        thread.join(2)
    assert not thread.is_alive() and not live.stops.pending()
