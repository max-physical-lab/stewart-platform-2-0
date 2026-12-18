"""The power verb's one handler: enable, release, stop, clear, reboot, and recover (the crank-level rig's
ladder). The backend is the rig (host/session/backends.py rig_kind_of): the crank-level rig (host/cranklevel/rigverbs.py power, under the engine's lock) or the
platform (host/served/realsession.py Session.power: the rules of host/safety/powerrules.py before the machine). Every verb but Enable ends what drove the machine, whether or not the G474 took it (the host
holds where it is): the platform's hold after the action, never a mode still running toward a target.
"""

from __future__ import annotations

import threading
import time

from host.cranklevel import rigverbs
import logging

from host import jsonlog
from host.link import wire
from host.machine import motorsupply
from host.cal import zerogate
from host.base.rigdata import CRANK
from host.session.backends import rig_kind_of
from host.session.basicmodes import at_rest


# A crank power Stop returns after: the G474 has answered its stop (request_stop: up to the link's REPLY_TIMEOUT, 0.5 s, before any lock wait),
# then at most STOP_WAIT_S for the engine's lock, then (when it gets the lock) the settle's store write and the stop. A busy lock hands the
# state to a thread (`_stop_state`), so the verb returns after the G474's answer and the wait, never after the zero that holds the lock.
STOP_WAIT_S = 0.2


def _settle_then_stop(eng, leg):
    """The Stop's settle and the stop's state, both under the engine's lock, the stop never skipped: the settle never raises, and the power stop's
    state runs in the finally (round 7 P5). Returns (the settle to save, the stop's I/O): both run by `_after_release`, after the caller releases
    the lock (#254, #267)."""
    try:
        pend = eng.settle_trim()
    finally:
        tail = rigverbs.crank_power(eng, "stop", leg)
    return pend, tail


def _after_release(eng, pend, tail) -> None:
    """The Stop's I/O, with the engine's lock released (#254, #267): the G474 stop and the event-log lines (the tail), then the trim's zero is
    written (the settle). A Stop's own I/O: never refused, and it never holds R."""
    if tail is not None:
        tail()
    if pend:
        pend.save()


def _stop_state(live, leg) -> None:
    """A crank power Stop's engine state, applied when the lock frees (the zero that held it ends): settle, then the stop, then the refusal of a
    zero that was not saved, said to every page (this thread answers no call: the verb returned already). The pending token this thread holds
    (`take_stop_token`) is given back once the state is applied (round 9 BLOCK 3, BLOCK 2)."""
    try:
        with live.crank.lock:
            pend, tail = _settle_then_stop(live.crank, leg)
        _after_release(live.crank, pend, tail)
        live.crank.settle_refusal()
    except ValueError as e:
        live._out({"type": "error", "message": str(e)})
    finally:
        live.stops.give_token()


def _platform_stop(live, leg) -> None:
    """A platform power Stop (round 10 B1): the machine is told first, before any lock (drive_power takes none for a Stop). Its trailing hold
    (the trim's freeze, the mode's hand-over) runs under the runner's lock, waited for at most STOP_WAIT_S; a busy lock hands the hold to a
    thread, and the Stop's token is held until that hold is applied (given back there)."""
    s, sp = live.snapshot()
    try:
        s.drive_power("stop", leg=leg)
    finally:
        lock = s.runner.lock
        if lock.acquire(timeout=STOP_WAIT_S):
            try:
                end = live.hold_locked(None, True, session=s, spec=sp)
            finally:
                lock.release()
            live.hold_after(end, None, session=s)
        else:
            live.stops.take_token()  # the thread's own: pending until its hold is applied (it gives it back)
            try:
                threading.Thread(
                    target=live.end.guarded(lambda: _platform_stop_hold(live), "platform-stop-hold"),
                    daemon=True,
                    name="platform-stop-hold",
                ).start()
            except (
                BaseException
            ):  # a thread that did not start applies nothing: its token goes back and the Stop's error propagates
                live.stops.give_token()
                raise


def _platform_stop_hold(live) -> None:
    try:
        live.hold(stopped=True)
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


def motor(live, msg: dict) -> dict:
    """`power motor on|off|ask` (host/machine/motorsupply.py): one MPWR to the G474 -> the state it answers (motorsupply.state), and `unsaved` when what was asked could not be recorded; a refusal (the G474's words) is a ValueError. OFF is
    preceded by the last-pose write (Keeper.flush), is always taken and logged with who (the lease holder), then the platform holds (as every verb but Enable does); ON is refused here while a mode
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
        jsonlog.event(_LOG, logging.WARNING, "motor_power_off", f"motor power off: who={live.lease.holder}")
        live.hold()
    return said if unsaved is None else {**said, "unsaved": unsaved}


def power(live, msg: dict) -> dict | None:
    """One `power` command -> what `motor` answers (the supply's state); the other actions answer nothing (the frames say their effect)."""
    action = msg.get("action")
    if action == "motor":
        return motor(live, msg)
    rig = rig_kind_of(live)
    if action == "recover":
        if rig != CRANK:
            raise ValueError("power recover: this machine is not a crank-level rig")
        epoch = (
            live.admitted_epoch()
        )  # (a Stop admitted after this command voids the recovery, even when it waited on the lock: check_stop)
        with live.crank.lock:
            live.stops.check(epoch)
            live.crank.note = rigverbs.run(live.crank, "recover", msg, epoch)
        return
    leg = msg.get("leg")
    if (
        action == "enable" and (why := zerogate.gate(live)) is not None
    ):  # a re-zero's zeros are checked by a still first (host/calrun/zerocheck.py)
        raise ValueError(f"enable: {why}")
    if action not in wire.ACTIONS:
        raise ValueError(f"power: {action!r}: one of {wire.ACTIONS}")
    if rig == CRANK:  # the crank-level rig: its engine's own enable, release, stop (host/cranklevel/rigverbs.py power)
        if (
            action == "stop"
        ):  # (the Stop is pending from its admission: RealLive.command's token, given back when its state is applied)
            live.crank.request_stop(
                "operator (page)"
            )  # the G474 is told before any wait on the engine's lock (request_stop)
            if not live.crank.lock.acquire(
                timeout=STOP_WAIT_S
            ):  # a zero holds the lock: its end applies the engine's state (the thread below)
                live.stops.take_token()  # the thread's own: pending until the state is applied (it gives it back)
                try:
                    threading.Thread(
                        target=live.end.guarded(lambda: _stop_state(live, leg), "crank-stop-state"),
                        daemon=True,
                        name="crank-stop-state",
                    ).start()
                except BaseException:  # a thread that did not start applies nothing: its token goes back and the verb is refused with the error
                    live.stops.give_token()
                    raise
                return
            try:
                pend, tail = _settle_then_stop(
                    live.crank, leg
                )  # the trim's zero settles to what the machine applied, in the Stop's own lock section
            finally:
                live.crank.lock.release()
            _after_release(
                live.crank, pend, tail
            )  # the G474 stop and the log, then the trim's file write: outside R (#254, #267)
            live.crank.settle_refusal()  # a zero that was not saved: said after the machine is stopped
            return
        epoch = (
            live.admitted_epoch()
        )  # (the Stop count this command was admitted under: an Enable behind a later Stop is refused, #229)
        with live.crank.lock:
            tail = rigverbs.crank_power(live.crank, action, leg, epoch)
        if (
            tail is not None
        ):  # a release's I/O, outside R, in order after any Stop's; its refusal raises to the page (#274)
            live.crank.run_after_lock(tail)
        return
    if action == "stop":
        _platform_stop(live, leg)
        return
    epoch = (
        live.admitted_epoch()
    )  # (the Stop count this command was admitted under: a Stop that came since refuses an energizing verb, #228)
    try:
        if action in ENERGIZING:
            energize_locked(live, action, leg, epoch)
        else:
            live.session.drive_power(action, leg=leg)
    finally:
        if action != "enable":
            live.hold()


# The platform verbs that energize or re-energize a drive: each must check its admitted Stop count inside the runner's lock, the lock a Stop's
# hold takes, and send to the G474 in the same section (#228). `release` and `stop` de-energize and are never refused.
ENERGIZING = ("enable", "reboot", "clear")


def energize_locked(live, action: str, leg, epoch: int) -> None:
    """The one energizing helper of every platform verb that turns drives on (enable, clear, reboot; the H5 record's enable): under the runner's
    lock (R), all reads first (the View, the rules: `power_rules`), then the final Stop check, then the one write, with nothing between the check
    and the write but the write (#242). A Stop admitted during the write (its G474 stop is never queued behind R, so it may go out before this
    write) is answered inline here, under R: the drives are on for one serial write at most, never a queue or thread hop away from the stop."""
    s = live.session
    with s.runner.lock:
        s.power_rules(action, leg)  # I/O: every read comes before the final check
        live.stops.check(epoch)  # the final check; from here to the write, no I/O
        s.send_power(action, leg)  # the write
        if live.stops.came_since(epoch):  # (a brief admission-lock read: no I/O)
            s.machine.power("stop")  # the bound on the ON window: one serial write (docs/pitfalls.md)
