"""The power verb's one handler on the platform: the drive actions are hwc's (hwc.serve.machine.power: enable, release, stop, clear, reboot);
`motor`, the drives' supply switch, is here with its record and the lamp's. Neither the rules nor the G474 let the drives go while a crank moves.
"""

from __future__ import annotations

import logging
import time

from hwc.ops import jsonlog
from host.machine import light as lightmod
from host.machine import motorsupply


from hwc.serve.machine import power as powering
from hwc.serve.machine.modes import at_rest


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
        powering.hold(live, "motor power off")
    return said if unsaved is None else {**said, "unsaved": unsaved}


def power(live, msg: dict, page=None) -> dict | None:
    """One `power` command of `page` -> what `motor` answers (the supply's state); the other actions answer nothing (the frames say their effect).
    Enable, Release, Clear and Reboot are rowed in the job journal with who asked (`by`, as a Move's): host/served/jobs.py `power`."""
    if msg.get("action") == "motor":
        return motor(live, msg, page)
    powering.drives(live, msg, page)
