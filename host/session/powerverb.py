"""The power verb's one handler on the platform: enable, release, stop, clear, reboot and motor. Every verb but Enable ends what drove the
machine, whether or not the G474 took it (the host holds where it is): the platform's hold after the action, never a mode still running toward a target.
A Release holds first as well: neither the rules nor the G474 let the drives go while a crank moves, and a mode that keeps it moving would outlast the asking.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import Future, TimeoutError as FutureTimeout
from contextlib import nullcontext

import logging

from host import jsonlog
from host.link import stopnote, wire
from host.machine import light as lightmod
from host.machine import motorsupply
from host.safety.certify import Work
from host.session import leasing
from host.session.basicmodes import at_rest, cut


# A platform Stop waits at most this long for the runner's lock (the machine is told first; see `_platform_stop`).
STOP_WAIT_S = 0.2


class _StopSessionChanged(RuntimeError):
    """The session for which the board was told Stop is no longer active."""


def _platform_stop(live, leg) -> None:
    """A platform power Stop (round 10 B1): the machine is told first, before any lock (drive_power takes none for a Stop). Its trailing hold
    (the trim's freeze, the mode's hand-over) runs under the runner's lock, waited for at most STOP_WAIT_S; a busy lock hands the hold to a
    thread, and the Stop's token is held until that hold is applied (given back there)."""
    s, sp = live.snapshot()
    # Send the urgent Stop first; hand over the host Hold before awaiting the board's answer.
    with stopnote.confirmed() if stopnote.from_client() else nullcontext() as confirmation:
        try:
            s.drive_power("stop", leg=leg)
        finally:
            handover = _stop_handover(live, s, sp)
        if confirmation is not None:
            confirmation.wait()
            if handover is not None:
                try:
                    handover.result(timeout=confirmation.remaining())
                except FutureTimeout as e:
                    raise RuntimeError("the board accepted Stop; the host Hold is not yet confirmed") from e
            if not live.swap.acquire(timeout=confirmation.remaining()):
                raise RuntimeError("the board accepted Stop; the session is changing")
            try:
                if live.snapshot()[0] is not s:
                    raise RuntimeError("the board accepted Stop; the session changed before confirmation")
            finally:
                live.swap.release()


def _stop_handover(live, s, sp) -> Future | None:
    if _try_stop_hold(live, s, sp) == "held":
        return None
    live.stops.take_token()
    completed = Future()
    try:
        threading.Thread(
            target=live.end.guarded(lambda: _platform_stop_hold(live, s, sp, completed), "platform-stop-hold"),
            daemon=True,
            name="platform-stop-hold",
        ).start()
    except BaseException:  # a thread that did not start applies nothing: return its token and propagate the error
        live.stops.give_token()
        raise
    return completed


def _try_stop_hold(live, s, sp) -> str:
    if live.snapshot()[0] is not s:
        raise _StopSessionChanged("Stop session changed before host Hold")
    if not s.runner.lock.acquire(timeout=STOP_WAIT_S):
        return "runner"
    try:
        # Never wait for swap while holding the runner: demote takes swap first.
        if not live.swap.acquire(blocking=False):
            return "swap"
        try:
            if live.snapshot()[0] is not s:
                raise _StopSessionChanged("Stop session changed before host Hold")
            end = live.hold_locked(None, True, session=s, spec=sp)
        finally:
            live.swap.release()
    finally:
        s.runner.lock.release()
    live.hold_after(end, None, session=s)
    return "held"


def _platform_stop_hold(live, s, sp, completed: Future) -> None:
    try:
        while True:
            result = _try_stop_hold(live, s, sp)
            if result == "held":
                break
            if result == "swap":
                with live.swap:  # wait only after releasing the runner's lock
                    pass
        completed.set_result(None)
    except _StopSessionChanged as e:
        completed.set_exception(e)
        _LOG.warning("%s", e)
    except Exception as e:
        completed.set_exception(e)
        raise  # retain the thread guard's fatal handling
    finally:
        live.stops.give_token()


_LOG = logging.getLogger("host.session.powerverb")


def _motor_on_refused(s) -> str | None:
    """Why the motor power may not go on now (None: it may): the host drives (a run, a script, the ball's trial, a move under way: not at_rest), or a
    drive is on while the supply is on (a held drive's supply is not cut under it; with the supply OFF no drive can be on, whatever the last read said:
    that read is stale, and refusing on it would keep the supply off for ever)."""
    if not at_rest(s):
        return f"the {s.mode} mode is running: stop or hold it first (the G474 is not asked)"
    if "on" in s.status().drives and s.machine.motor_supply() != "off":
        return "a drive is on: release it first"
    return None


def _asked(s, state: str) -> str | None:
    """`on` / `off` into the session's supply record (host/safety/supplywant.py); a record that cannot be written never holds back the switch:
    -> the words that say so (None: saved)."""
    if (want := s.supply) is not None:
        try:
            want.ask(state)
        except OSError as e:
            why = want.unsaved(state, e)
            jsonlog.event(_LOG, logging.ERROR, "motor_want_not_saved", why)
            return why
    return None


def asked_lamp(s, level: float, keep: bool = True) -> str | None:
    """The level the board answered a `light set` with, into the session's lamp record (host/safety/lampwant.py), recorded after the
    send as an ON is; a record that cannot be written never holds back the lamp: -> the words that say so (None: saved)."""
    if (want := s.lamp) is not None:
        try:
            want.ask(level, keep)
        except OSError as e:
            why = want.unsaved(level, e)
            jsonlog.event(_LOG, logging.ERROR, "lamp_want_not_saved", why)
            return why
    return None


def restore_supply(s) -> None:
    """A supply asked on last and found off (every G474 reset leaves it off) is sent ON again, under the rules of `power motor on` (#912). The
    power-up companion calls it each look (host/served/realpowerup.py); the runner's lock orders it against the verb."""
    want = s.supply
    if want is None:
        return  # (a session without a supply record: open did not finish; nothing to say a look could add to)
    now = time.monotonic()
    with s.runner.lock:
        if s.machine.lost is not None:  # (a lost link: its last word on the switch is stale)
            want.note(f"the link is lost, so the supply is not read: {s.machine.lost}", now)
            return
        supply = s.machine.motor_supply()
        if (
            supply == "off" and (why := _motor_on_refused(s)) is not None
        ):  # (asked again at a later look: it uses up none of the restores)
            want.note(f"not owed yet: {why}", now)
            return
        if not want.due(supply, s.clock.now()):
            want.note(want.why, now)
            return
        want.note(None, now)
        s.machine.motor_power(motorsupply.LEVEL["on"])
    jsonlog.event(
        _LOG, logging.WARNING, "motor_power_restored", "the motor supply was off with `on` asked last: sent ON again"
    )


def restore_lamp(s) -> dict | None:
    """A lamp asked at a level last and found at another (every G474 reset leaves it at 0, #1781) is sent that level again. The power-up
    companion calls it each look (host/served/realpowerup.py) beside restore_supply; the lamp moves nothing, so no runner's lock and no
    refusal rules order it, and a lost link or an unreadable record sends nothing. -> the board's state after a level was sent, else None."""
    want = s.lamp
    if want is None or want.want is None:
        return None  # (no record to restore by: open did not finish, or the record cannot be read -- the supply's rule)
    if s.machine.lost is not None:
        want.why = f"the link is lost, so the lamp is not read: {s.machine.lost}"
        return None
    board = lightmod.get(s.machine)["level"]
    if not want.due(board):
        want.why = None
        return None
    want.why = None
    got = lightmod.set_level(s.machine, want.want)
    jsonlog.event(
        _LOG,
        logging.WARNING,
        "lamp_restored",
        f"the lamp read {board:g} with {want.want:g} asked last: sent again",
    )
    return got


def _hold(live, why: str) -> None:
    """The platform holds, and what drove it was ended by `why`."""
    cut(live.session.host, why)
    live.hold()


def motor(live, msg: dict, page=None) -> dict:
    """`power motor on|off|ask` (host/machine/motorsupply.py): one MPWR to the G474 -> the state it answers (motorsupply.state), and `unsaved` when what was asked could not be recorded; a refusal (the G474's words) is a ValueError. OFF is
    preceded by the last-pose write (Keeper.flush), is always taken and logged with who sent it (`page`: it runs with its page gone and nobody leading too), then the platform holds (as every verb but Enable does); ON is refused here while a mode
    runs or a drive is on, and by the G474 within its off-dwell."""
    state = msg.get("state")
    if state not in motorsupply.STATES:
        raise ValueError(f"power motor: {state!r}: one of {motorsupply.STATES}")
    s = live.session
    if (
        state == "off" and s.keeper is not None
    ):  # (the reads end with the supply; outside the tick's lock: it waits and fsyncs, #907)
        s.keeper.flush()
    unsaved = None
    with s.runner.lock:
        if state == "on" and (why := _motor_on_refused(s)) is not None:
            raise ValueError(f"power motor on: {why}")
        if state == "off":  # (recorded before the cut: a hub that dies here still leaves it off, #912)
            unsaved = _asked(s, state)
        said = motorsupply.state(s.machine.motor_power(motorsupply.LEVEL[state]))
        if state == "on":
            unsaved = _asked(s, state)
    if state == "off":
        jsonlog.event(_LOG, logging.WARNING, "motor_power_off", f"motor power off: who={page}")
        _hold(live, "motor power off")
    return said if unsaved is None else {**said, "unsaved": unsaved}


def power(live, msg: dict, page=None) -> dict | None:
    """One `power` command of `page` -> what `motor` answers (the supply's state); the other actions answer nothing (the frames say their effect).
    Enable, Release, Clear and Reboot are rowed in the job journal with who asked (`by`, as a Move's): host/served/jobs.py `power`."""
    action = msg.get("action")
    if action == "motor":
        return motor(live, msg, page)
    leg = msg.get("leg")
    if action not in wire.ACTIONS:
        raise ValueError(f"power: {action!r}: one of {wire.ACTIONS}")
    if action == "stop":
        _platform_stop(live, leg)
        return
    by = {"page": None, "role": "host"}  # mutant: who is lost  # (host/session/leasing.py: who asked, as the journal rows it)
    try:
        if action in ENERGIZING:
            energize_locked(live, action, leg, live.work, by=by)
        else:
            if action == "release":
                _hold(live, "power release")
            live.session.drive_power(action, leg=leg, by=by)
    finally:
        if action != "enable":
            _hold(live, f"power {action}")


# The platform verbs that energize or re-energize a drive: each must check its admitted Stop count inside the runner's lock, the lock a Stop's
# hold takes, and send to the G474 in the same section (#228). `release` and `stop` energize nothing: no Stop count refuses them.
ENERGIZING = ("enable", "reboot", "clear")


def energize_locked(live, action: str, leg, work: Work, by: dict | None = None) -> None:
    """The one energizing helper of every platform verb that turns drives on (enable, clear, reboot): under the runner's
    lock (R), all reads first (the View, the rules: `power_rules`), then the final check that its `work` is not over, then the one write, with nothing between the check
    and the write but the write (#242). A Stop admitted during the write (its G474 stop is never queued behind R, so it may go out before this
    write) is answered inline here, under R: the drives are on for one serial write at most, never a queue or thread hop away from the stop."""
    s = live.session
    with s.runner.lock:
        s.power_rules(action, leg)  # I/O: every read comes before the final check
        work.check()  # the final check; from here to the write, no I/O
        s.send_power(action, leg, by=by)  # the write
        if live.stops.came_since(work.epoch):  # (a brief admission-lock read: no I/O)
            s.machine.power("stop")  # the bound on the ON window: one serial write (docs/pitfalls.md)
