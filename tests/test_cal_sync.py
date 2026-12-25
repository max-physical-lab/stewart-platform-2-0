"""The calibrated zeros the host tells the realtime daemon (host/served/orders.py `cal_late`, #1961). A `set_cal_zero` the daemon did not answer in
time is said once and sent again; until it is taken a stream pauses, a new motion and an Enable are refused, and a hold still goes out. The
second in a row is the host's death, as two lost holds are (tests/test_stop_rests.py). An Enable is refused as well while a calibration is on its way
(`enable_late`): zeros that arrive on a machine that is on turn its cranks."""

import json
import os
import signal
import threading
import time
from types import SimpleNamespace

import numpy as np
import psutil
import pytest

from host.base.refused import CAL_LATE, Refused, refused_for
from host.cal import zerogate
from host.cal.calibrate import HOME
from host.link.calmodel import COUNT, same_zeros
from host.rtclient.conn import RtError, RtRpcRefused
from host.served.realmove import Go
from host.served.rtrun import RtRunner
from host.session.host import Follow, Hold
from kin.lash import LashIK
from tests.livestub import host_stub, live_stub, resting_machine, rt_runner_stub, session_stub, started
from tests.machinestub import Answer, DaemonStub
from tests.realws import claimed_ws, emu_server, enable_on, home_on, next_msg, run, until
from tests.rtstub import sp2_daemon_binary
from tests.test_real_stop_epoch import plan_stub
from tests.waiting import wait_until

LATE = RtError("IPC RPC 'set_cal_zero' (id=7) timed out after 1.00 s")
FULL = RtRpcRefused("cmd queue full")
ZERO, NEW = 0.01, 0.02  # rad, leg 0
BACKLASH = np.radians([0.8, 2.3, 1.1, 1.6, 0.9, 2.0])  # rad, one a leg: the size the real drives' has


def _recovery_home() -> Go:
    """A Home bound to the camera's whole-turn proof (host/cal/zerogate.py arm_home_recovery), with the evidence at hand."""
    go = Go(plan_stub())
    go.recovery_epoch, go.recovery_check = 0, lambda: None
    go.recovery_deadline = lambda: time.monotonic() + 60.0
    return go


def _stream() -> Follow:
    return Follow(lambda t: np.zeros(6))


def _runner(*zeros: Answer, **answers: list[Answer]) -> tuple[RtRunner, DaemonStub, list]:
    """(a runner that holds, its host's calibration ZERO not told yet; its daemon, which answers the zeros it is told by `zeros` in turn; the rows it
    logs)."""
    rows: list = []
    runner = rt_runner_stub(
        host=host_stub(power="on", cal=np.full(6, ZERO)),
        log=SimpleNamespace(add=lambda kind, **fields: rows.append((kind, fields))),
    )
    runner.machine.client = daemon = DaemonStub(lambda cmd: None, set_cal_zero=list(zeros), **answers)
    runner.machine.turns_proven, runner.machine.turns_epoch = True, 0
    return runner, daemon, rows


def _passes(runner: RtRunner, n: int = 2) -> None:
    """Rounds of the runner's loop. Two: what has changed is told, and its answer looked at."""
    for _ in range(n):
        runner.orders.step()


def _sent(daemon: DaemonStub) -> list[str | float]:
    """What the daemon was sent, in order, a zero as its leg 0."""
    return [
        round(what["cal"][0], 6) if cmd == "set_cal_zero" else cmd
        for cmd, what in zip(daemon.sent, daemon.params, strict=True)
    ]


def _told(daemon: DaemonStub) -> list[float]:
    return [what["cal"][0] for what in daemon.of("set_cal_zero")]


def _slow() -> tuple[Answer, threading.Event]:
    """An answer that comes when its event is set."""
    comes = threading.Event()
    return Answer(comes=comes), comes


class _Awaited(Answer):
    """An answer that comes once somebody waits for it."""

    def __init__(self) -> None:
        super().__init__(comes=threading.Event())

    def wait(self) -> str:
        assert self.comes is not None
        self.comes.set()
        return super().wait()


def test_a_wave_whose_zeros_answer_is_held_keeps_its_command_on_the_path():
    """#1998: while the loop waits for one `set_cal_zero` answer no pose went out, the daemon braked the plate, and the script's clock
    had run on by the wait: the next target lay far along the wave, and the straight command to it left the certified path. From the
    wire: every straight command between two sent targets stays within the certificate's ball of the whole path."""
    from host.rules.scriptmath import Script
    from host.session.scriptrun import AtHome, ScriptRun
    from space.error import ERR

    from tests.manualclock import ManualClock

    runner, daemon, _rows = _runner(Answer(), Answer(LATE), Answer())
    clock = ManualClock()
    runner.clock = clock
    wave = Script(
        "wave held",
        lambda t: np.array([15.0 * np.sin(np.pi * t), 0.0, 0.0, 4.0 * np.cos(np.pi * t), 0.0, 0.0]),
        8.0,
    )
    started(runner, ScriptRun("wave held", AtHome(np.zeros(6)), 0.0, script=wave))

    def passes_until(end: float) -> None:
        while clock.t < end - 1e-9:
            clock.t = min(end, clock.t + 0.005)
            runner.orders.step()

    passes_until(2.5)
    runner.host.cal = np.full(6, NEW)
    runner.orders.step()  # (the zeros go out; their answer is the late one)
    clock.t += 0.9  # (the loop is held waiting for that answer: no pose goes out)
    passes_until(clock.t + 0.5)
    sent = [np.asarray(p, float) for p in daemon.of("target")]
    assert len(sent) > 100  # (the premise: the wave was streamed before and after the wait)
    path = np.array([wave.trajectory(t) for t in np.arange(0.0, 8.0, 0.002)])
    e, rho = float(ERR["e"]), float(ERR["rho"])

    def off(p: np.ndarray) -> float:
        d = path - p
        return float((np.linalg.norm(d[:, :3], axis=1) + rho * np.radians(np.linalg.norm(d[:, 3:], axis=1))).min())

    worst = 0.0
    for a, b in zip(sent, sent[1:], strict=False):
        for f in np.linspace(0.0, 1.0, 11):
            worst = max(worst, off(a + (b - a) * f))
    assert worst <= e, f"the commanded pose left the path by {worst:.2f} mm (the ball is {e} mm)"


@pytest.mark.parametrize("error", [LATE, FULL], ids=["timed out", "queue full"])
@pytest.mark.parametrize(
    ("mode", "begins"),
    [
        (lambda: Go(plan_stub()), "start_trajectory"),
        (_recovery_home, "start_recovery"),
        (_stream, "target"),
    ],
    ids=["a move", "a recovery home", "a stream"],
)
def test_no_motion_begins_before_the_daemon_took_the_zeros(mode, begins, error):
    """A start is refused until then, and the same one goes a moment later (`PASSING`). One whose calibration changes while the daemon is made ready is
    refused too; one that finds it on its way waits for the answer."""
    runner, daemon, rows = _runner(Answer(error))
    with pytest.raises(Refused, match="not confirmed") as e:
        started(runner, mode())
    assert e.value.code == CAL_LATE and isinstance(runner.host.mode, Hold)
    _passes(runner)
    started(runner, mode())
    _passes(runner, 1)
    assert [x for x in _sent(daemon) if x != "load_trajectory"][:3] == [ZERO, ZERO, begins]
    assert rows == [("cal_sync_late", {"why": str(error)})]
    assert daemon.within["set_cal_zero"] == 1.0  # (a second one lost ends the host: not sooner)
    ready, (slow, comes), before = runner.orders.ready(mode()), _slow(), _sent(daemon)
    runner.host.cal, daemon.answers["set_cal_zero"] = np.full(6, NEW), [slow]
    with runner.lock, pytest.raises(Refused, match="just changed"):
        runner.orders.install(ready, lambda: None)
    assert _sent(daemon) == [*before, NEW]
    comes.set()
    _passes(runner, 1)
    awaited: list[Answer] = [_Awaited()]
    runner.host.cal, daemon.answers["set_cal_zero"] = np.full(6, ZERO), awaited
    started(runner, mode())


def test_a_move_under_way_when_an_answer_is_lost_is_not_started_again():
    runner, daemon, _rows = _runner(Answer(), Answer(LATE))
    started(runner, Go(plan_stub()))
    for zero in (NEW, ZERO):
        runner.host.cal = np.full(6, zero)
        _passes(runner, 3)
    assert _sent(daemon) == [ZERO, "load_trajectory", "start_trajectory", NEW, NEW, ZERO]


def test_a_stream_under_way_pauses_when_an_answer_is_lost_until_the_daemon_took_the_zeros():
    runner, daemon, _rows = _runner(Answer(), Answer(LATE))
    started(runner, _stream())
    _passes(runner, 1)
    runner.host.cal = np.full(6, NEW)
    _passes(runner, 3)
    assert _sent(daemon) == [ZERO, "target", NEW, "target", NEW, "target"]  # (the second round sent no target)


def test_a_lost_hold_and_lost_zeros_are_two_first_ones_and_neither_waits_for_the_other():
    runner, daemon, rows = _runner(Answer(LATE), hold=[Answer(LATE)])
    with runner.lock:
        runner.orders.hold()
    _passes(runner, 4)
    assert _sent(daemon) == ["hold", ZERO, "hold", ZERO]
    assert [kind for kind, _ in rows] == ["hold_unanswered", "cal_sync_late"]


def test_the_second_in_a_row_ends_the_host():
    runner, daemon, rows = _runner(Answer(LATE), Answer(LATE))
    runner.start()
    try:
        wait_until(lambda: "stop" in daemon.sent, 5.0, "the stop to the drives")
    finally:
        runner.stop()
    assert _sent(daemon) == ["hold", ZERO, ZERO, "stop"] and str(LATE) in str(runner.failed)
    assert [kind for kind, _ in rows][:2] == ["cal_sync_late", "host_died"]


def test_a_zero_that_was_taken_between_two_lost_ones_starts_the_count_over():
    runner, daemon, rows = _runner(Answer(LATE), Answer(), Answer(LATE))
    _passes(runner, 3)
    runner.host.cal = np.full(6, NEW)
    _passes(runner, 3)
    assert _sent(daemon) == [ZERO, ZERO, NEW, NEW] and [kind for kind, _ in rows] == ["cal_sync_late"] * 2


def test_the_fifth_late_answer_within_the_window_ends_the_host_even_if_none_were_in_a_row():
    """#2002: late every other time never triggers the second-in-a-row death, and blocked the loop for most of a motion besides the
    log rows. The fifth within the window ends the host the same way, with the count in its words."""
    answers = [Answer(LATE), Answer()] * 4 + [Answer(LATE)]
    runner, daemon, rows = _runner(*answers)
    _passes(runner, 3)  # (the first late answer, then the resend taken)
    for zero in (NEW, ZERO, NEW):
        runner.host.cal = np.full(6, zero)
        _passes(runner, 3)
    runner.host.cal = np.full(6, ZERO)
    _passes(runner, 1)  # (the fifth late one goes out)
    with pytest.raises(RtError, match="5 late answers to 'set_cal_zero' within 60 s"):
        runner.orders.step()
    assert [k for k, _ in rows] == ["cal_sync_late"] * 4  # (the fifth is the death's words, not a row)
    assert len(_told(daemon)) == 9


def test_a_trim_drop_the_daemon_tells_is_logged_once_shown_and_the_zeros_count_as_late_until_taken_again():
    """#1995: the daemon dropped its trim and said so in the telemetry. The rise is logged once, the frame shows the count, and
    the zeros count as late (the refusal does not say a Stop froze the trim) until the daemon has taken them again: the host
    tells them though its own value never changed."""
    from host.rtclient.protocol import FLAG_LINK_UP, TELEMETRY_BYTES, decode_telemetry
    from host.session import hostframe

    runner, daemon, rows = _runner()
    runner.host.measured = lambda: np.zeros(
        6
    )  # (the stub's sync reads no local time: the frame here says the trim count)
    runner.host.read_age_ms = lambda: None
    _passes(runner)
    assert runner.orders.cal_late is None and len(_told(daemon)) == 1
    snap = decode_telemetry(bytes(TELEMETRY_BYTES))._replace(
        ticks=1,
        trim_drops=1,
        trim_without=True,
        flags=FLAG_LINK_UP,
        state="on",
        qok=0x3F,
        drives=("on",) * 6,
        t_read=(0.0,) * 6,
        q_read=(0.0,) * 6,
        pose=(0.0,) * 6,
        q_cmd=(0.0,) * 6,
    )
    runner.on_telemetry(snap)
    runner.mirror_host()
    assert rows == [("trim_dropped", {"drops": 1})]
    late = runner.orders.cal_late
    assert late is not None and "dropped the calibrated zeros 1 times" in str(late) and "Stop" not in str(late)
    assert hostframe.block(runner.host, runner.machine.status(), silence=hostframe.NO_SILENCE)["trimDropped"] == 1
    runner.on_telemetry(snap._replace(ticks=2))
    runner.mirror_host()
    assert rows == [("trim_dropped", {"drops": 1})]  # (the same count again is no new drop)
    _passes(runner)
    assert runner.orders.cal_late is None and len(_told(daemon)) == 2  # (told again, and taken again)


def test_a_zero_back_at_what_the_daemon_last_took_is_sent_after_a_lost_one():
    """A lost answer does not say whether the daemon took the zero: what it holds is known again only once it takes another."""
    runner, daemon, _rows = _runner(Answer(), Answer(LATE))
    _passes(runner)
    runner.host.cal = np.full(6, NEW)
    _passes(runner, 1)
    runner.host.cal = np.full(6, ZERO)
    _passes(runner)
    assert _sent(daemon) == [ZERO, NEW, ZERO]


def test_nothing_starts_and_no_drive_is_enabled_while_the_zeros_are_not_confirmed():
    slow, comes = _slow()
    runner, _daemon, _rows = _runner(Answer(LATE), slow)
    session = session_stub(host=runner.host, runner=runner, machine=resting_machine())
    live = live_stub(session=session, spec=SimpleNamespace(kind="emu"))
    _passes(runner)
    for action in ("move", "move_home"):
        for installing in (False, True):
            why = zerogate.drive_gate(live, installing=installing, action=action)
            assert why is not None and "not confirmed" in why and refused_for(action, why).code == CAL_LATE
    with pytest.raises(Refused, match="enable: .*not confirmed") as e:
        session.power_rules("enable")
    assert e.value.code == CAL_LATE
    assert session.power_rules("stop") is False and session.power_rules("release") is True  # (off already)
    comes.set()
    _passes(runner, 1)
    assert zerogate.drive_gate(live) is None and session.power_rules("enable") is False


def _enable(runner: RtRunner) -> str | None:
    """The code an Enable is refused with now (None: it goes)."""
    try:
        session_stub(host=runner.host, runner=runner, machine=resting_machine()).power_rules("enable")
    except Refused as e:
        return e.code
    return None


def test_no_drive_is_enabled_on_a_calibration_that_is_still_on_its_way():
    (first, first_comes), (second, second_comes), (third, third_comes) = _slow(), _slow(), _slow()
    runner, daemon, _rows = _runner(first, second, third)
    assert _enable(runner) == CAL_LATE  # (the session's first one, not told yet)
    _passes(runner)
    assert _enable(runner) == CAL_LATE
    first_comes.set()
    _passes(runner, 1)
    assert _enable(runner) is None
    runner.host.cal = np.full(6, NEW)
    assert _enable(runner) == CAL_LATE  # (no round of the loop has seen it)
    _passes(runner)
    assert _enable(runner) == CAL_LATE
    runner.host.cal = np.full(6, ZERO)  # what the daemon took before, with NEW on its way
    _passes(runner)
    assert _enable(runner) == CAL_LATE and runner.orders.cal_late is None
    second_comes.set()  # (it has taken NEW, which is not the host's any more)
    _passes(runner)
    assert _enable(runner) == CAL_LATE
    third_comes.set()
    _passes(runner, 1)
    assert _enable(runner) is None and _sent(daemon) == [ZERO, NEW, ZERO]


def test_an_enable_does_not_wait_for_the_trim_of_the_backlash():
    """With the drives off that trim changes with each count of the encoders: the calibration is the daemon's already."""
    runner, daemon, _rows = _runner(Answer(), _slow()[0])
    _passes(runner)
    trim = runner.host.trim_target
    runner.host.trim_target = lambda: trim() + 1e-4
    _passes(runner)
    assert len(_told(daemon)) == 2 and _enable(runner) is None


def test_a_calibration_that_leaves_the_zeros_as_they_were_told_is_the_daemons():
    """One changed by less than the sum with the trim can show: nothing is sent for it."""
    runner, daemon, _rows = _runner()
    _passes(runner)
    runner.host.trim_target = lambda: np.full(6, ZERO)
    runner.host.cal = np.full(6, NEW)
    _passes(runner)
    assert _enable(runner) is None and _sent(daemon) == [ZERO]


def test_a_plate_in_motion_does_not_tell_the_daemon_its_zeros_again():
    """#2035: the backlash's offset comes out with other last bits at each setpoint. It was told each time, 50 times a second on a moving plate, and
    no target went out before the daemon had answered."""
    runner, daemon, _rows = _runner()
    started(runner, _stream())
    runner.host.lash = LashIK(runner.host.ik, BACKLASH)
    _passes(runner)
    offsets = set()
    for i in range(30):
        runner.host.setpoint = np.array([2 * np.sin(i), np.cos(i), 0.0, 4 * np.sin(i / 3), 3 * np.cos(i / 5), 0.0])
        offsets.add(runner.host.trim_target().tobytes())
        _passes(runner)
    assert len(offsets) == 30  # (the premise: no two are bit for bit the same)
    assert len(_told(daemon)) == 2  # (the calibration, and with the backlash)


def test_zeros_that_creep_are_told_before_they_are_a_count_off():
    runner, daemon, _rows = _runner()
    _passes(runner)
    for i in range(1, 13):
        runner.host.cal = np.full(6, ZERO + i * COUNT / 5)
        _passes(runner)
        assert _enable(runner) is None and abs(_told(daemon)[-1] - runner.host.cal[0]) <= COUNT / 2 + 1e-9
    assert len(_told(daemon)) == 5  # (each third step is 0.6 of a count on)


def test_a_calibration_a_single_count_away_is_told_and_an_enable_waits_for_it():
    slow, comes = _slow()
    runner, daemon, _rows = _runner(Answer(), slow)
    _passes(runner)
    runner.host.cal = np.full(6, ZERO + COUNT)
    _passes(runner)
    assert len(_told(daemon)) == 2 and _enable(runner) == CAL_LATE
    comes.set()
    _passes(runner, 1)
    assert _enable(runner) is None


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        (None, None, True),
        (None, (0.0,) * 6, False),
        ((0.0,) * 6, None, False),
        ((ZERO,) * 6, (ZERO,) * 5 + (ZERO + 0.4 * COUNT,), True),
        ((ZERO,) * 6, (ZERO,) * 5 + (ZERO - 0.6 * COUNT,), False),
        ((float("nan"),) * 6, (float("nan"),) * 6, False),
    ],
)
def test_zeros_are_the_same_within_half_a_count_of_every_leg(a, b, same):
    assert same_zeros(a, b) is same


def test_a_daemon_that_is_still_for_a_second_during_a_move_does_not_end_the_hub():
    """REAL 2026-12-24 (`quiet-daemon`): the daemon's process stopped for longer than the host waits for its answer, with the zeros to be told. Meanwhile
    the hub says so, and serves no `on` from the last frame (#2003). The daemon takes its own pause for a lost link and tells the board to stop; the
    same hub enables again and moves."""

    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _me = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            await until(lambda: isinstance(live.session.host.mode, Hold), 60)
            s = live.session
            path = str(sp2_daemon_binary())
            (daemon,) = [p.pid for p in psutil.Process().children(recursive=True) if p.cmdline()[:1] == [path]]
            up = [*map(float, HOME[:2]), float(HOME[2]) + 12.0, *map(float, HOME[3:])]
            await a.send_str(json.dumps({"type": "move", "target": up, "speed": 0.05}))
            await next_msg(a, "planned", timeout=90)
            go = s.host.mode
            assert isinstance(go, Go)
            await until(lambda: go.t0 is not None, 60)
            os.kill(daemon, signal.SIGSTOP)
            try:
                with s.runner.lock:
                    s.host.cal = np.full(6, 1e-3) + (0.0 if s.host.cal is None else np.asarray(s.host.cal, float))
                await until(lambda: s.runner.failed or s.log.events("cal_sync_late"), 10)
                assert (
                    "sp2-daemon has said nothing" in str(s.machine.lost) and s.status().state == s.host.power == "fault"
                )
                assert isinstance(s.host.mode, Hold) and s.log.events("daemon_silent")[-1]["why"] == s.machine.lost
            finally:
                os.kill(daemon, signal.SIGCONT)
            assert s.runner.failed is None, s.runner.failed
            await until(lambda: s.machine.lost is None and s.status().state == "stopped", 60)
            await until(lambda: s.runner.orders.cal_late is None, 10)
            assert s.runner.failed is None and not live.fatal and s.log.events("host_died") == []
            await enable_on(a, live, 60)
            await home_on(a, live)
            await until(lambda: isinstance(s.host.mode, Hold) and (live.idle.moved or {}).get("outcome") == "done", 60)
            assert s.runner.failed is None and s.status().state == "on", live.idle.moved
            await a.close()

    run(body(), 300)
