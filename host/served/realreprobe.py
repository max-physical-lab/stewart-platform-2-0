"""Control taken back with no person, over a connected link: the reprobe (release what came up enabled, reboot each silent leg) and the wait for the
motor power (a session whose drives give no read stays connected and asks again every period, a leg that answers and does not boot at a growing
interval: host/served/reboots.py). Functions over the session (host/served/realsession.py
Session), which keeps them under the 500-line rule; tests call them as `Session.reprobe(stand_in)` and `Session.power_step(stand_in)`."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np

from hwc.ops import jsonlog
from hwc.motor.fwcfg import const
from hwc.motor.linkvocab import LinkError, Unanswered
from hwc.serve.refused import Refused
from host.session.ready import NotReady, missing
from host.safety.powerrules import WaitingLike, wait_refusal
from . import realturn

_log = logging.getLogger(__name__)
PING_WAIT = (
    const("PING_PERIOD") + const("NO_REPLY") + 0.1
)  # link s: from the first status, the longest a heartbeat's report of a drive that is there can take (a period, the answer's wait, a margin)


@dataclass
class Waiting:
    """What a session still owes while its drives give no read: the legs that do not (the last look), and what its open does once every leg reads
    (the whole-turn keeper's start: Session.start_keeper's arguments). The session is connected meanwhile: its tick runs and its link is up."""

    legs: list[int]
    why: str
    finish: (
        tuple | None
    )  # None: the session already ran (await_turns): its keeper is started, and is only asked to check
    heartbeat: bool = False  # the G474 reports the drives that come back (Status.back): a look costs nothing, so the Powerup looks often (realpowerup.FAST_PERIOD)


def refuse_while_waiting(
    w: WaitingLike | None,
    action: str,
    leg: int | None = None,
    back: tuple[int, ...] | None = None,
    reads_all: bool = False,
) -> None:
    """Refuses (Refused, code no_motor_power) every drive and every power verb while `w` (the session's `waiting`) is set, except Stop (the caller
    never passes it here) and Release (the wait's own reprobe also releases the drives, _drives_off, and a release
    leaves `w` in place, so the next look goes on). Two more exemptions: a reboot of a leg whose drive answers (`back`: the G474's Status.back); and
    an Enable while `reads_all` (STATUS came and every leg reads). With every leg read, the wait holds only turns the camera has not confirmed or
    disagrees with (Turns.unconfirmed, Turns.bad); Enable holds each drive where its encoder reads whatever label its turn carries
    (firmware/g474/test/ut_enable_turn.c, case a), and no motion is let through until the turn proof passes (Session.require_on).
    The predicate is host/safety/powerrules.py wait_refusal: can_all draws the same refusal, so the page offers nothing this refuses."""
    if (r := wait_refusal(action, w, leg, back, reads_all)) is not None:
        raise Refused(r.message, code=r.code)


def _silent(st) -> list[int]:
    return [i for i in range(len(st.q)) if not np.isfinite(st.q[i])]


def _returned(s, st, ping_wait: float):
    """(the status, the legs to recover now). A G474 with the drive heartbeat reports the legs whose drive is back (Status.back): those, and `ping_wait` link s
    are waited for the report of the legs it has not made yet (an open: the first ping of a freshly booted G474 is up to a period away; a look of the
    waiting loop does not wait, the next look finds it). A G474 without it is probed the old way: every silent leg."""
    silent = _silent(st)
    if st.back is None:
        return st, silent
    end = s.clock.now() + ping_wait
    while not set(silent) <= set(st.back) and s.clock.now() < end:
        s.clock.sleep(0.01)
        st = s.machine.status()
        silent = _silent(st)
        if st.back is None:  # (a link that was re-made to another firmware)
            return st, silent
    return st, [i for i in silent if i in st.back]


def reprobe(s, settle: float, off_wait: float, ping_wait: float = 0.0) -> list[int]:
    """Session.reprobe's body (its docstring says what it is for)."""
    end = s.clock.now() + settle
    while s.host.enc is None and s.clock.now() < end:  # (the first status: the state and the reads it carries)
        s.clock.sleep(0.01)
    st = s.machine.status()
    if over := s.turns.boots.see(st, realturn.named_legs(s.machine), s.clock.now()):
        _hand_over(s, st, over)
    silent = _silent(st)
    if (
        st.state not in ("fault", "off") or not silent
    ):  # (off: released with a leg left unread, the G474 reboots it there too)
        return []
    st, silent = _returned(s, st, ping_wait)
    if st.state not in ("fault", "off") or not silent:
        return []
    rebooted = recover_then_reboot(s, st, silent, off_wait)
    found = (st.fault, tuple(st.drives), tuple(silent))
    # (the wait looks every 0.1 s and may go on for days: a look that found what this wait has logged before is no event, nor is one more try of a leg
    # handed over, whose words count them, or they wash the event ring, #657)
    if set(rebooted) - s.turns.boots.handed() or found not in s.turns.looked:
        s.turns.looked.add(found)
        s.log.add("reprobe", legs=rebooted, fault=st.fault, drives=list(st.drives))
    return rebooted


def _hand_over(s, st, over: dict[int, str]) -> None:
    """The legs whose boots keep failing and their words (host/served/reboots.py): logged once, as an error; the wait goes on trying them, and on
    saying them (power_step)."""
    why = realturn.by_reason(tuple(over.values()))
    s.log.add("boot_keeps_failing", legs=list(over), fault=st.fault, why=list(why))
    jsonlog.event(_log, logging.ERROR, "boot_keeps_failing", "; ".join(why))


def recover_then_reboot(s, st, silent: list[int], off_wait: float) -> list[int]:
    """The legs the G474 named ambiguous (its HEALTH tail: realturn.named_legs) get their whole turn from the host's own sources first
    (host/served/realturn.py): only those the host can stand behind are rebooted, with the q_ref they were given; the others as before.
    Once the drives are off the picks are read again, and only those are sent (#1419): a HEALTH or a camera pose read before the release is
    not what the G474 holds after it. A leg named at either read is rebooted only once its q_ref was sent. Any other is rebooted, and its drive
    released for it, only when it is due a try (host/served/reboots.py)."""
    named, picks = _named_picks(s, st, silent)
    accepted = [p.leg for p in picks if p.accepted]
    now = s.clock.now()
    due = [i for i in silent if i in named or s.turns.boots.due(i, now)]
    if (
        any(st.drives[i] != "off" for i in due) or (accepted and st.state != "off")
    ):  # (a silent leg's own drive came up enabled: off first, the G474 refuses to reboot THAT leg while it holds torque; CONFIG q_ref is taken off only)
        if (why := _still_on(s, st, off_wait)) is not None:
            return _reboot(s, st, _not_released(s, st, due, named, accepted, why), silent)
        # (another leg's drive on is no reason to wait: the reboot of a leg needs only that leg disabled, fw_power.c fw_reboot, and a
        # release is refused while a leg's boot failed, so waiting for every drive off while a leg is still to come back was a deadlock, bench 12-11)
        named_now, picks = _named_picks(
            s, st, silent
        )  # the act-time read (#1419): the HEALTH and the camera as the release left them
        named = sorted(set(named) | set(named_now))
    sent: list[int] = []
    if picks:
        sent = realturn.send(s, s.turns, picks, s.clock.now())
        realturn.prune(s.turns, silent)
    plain = set(due) - set(named)
    return _reboot(s, st, [i for i in silent if i in plain or i in sent], silent)


def _still_on(s, st, off_wait: float) -> str | None:
    """Every drive off (None), or why not. Without the heartbeat (`st.back` None) no try is counted, so it is raised."""
    try:
        _drives_off(s, off_wait)
    except (ValueError, StillOn) as e:
        if st.back is None:
            raise
        return str(e)
    return None


def _not_released(s, st, due: list[int], named: list[int], accepted: list[int], why: str) -> list[int]:
    """A release that was not taken is an attempt of each leg that needed it -> the legs of `due` that need none, to be rebooted as they are: the
    G474 refuses a release while a leg's boot failed (fw_power.c power_release), and only that leg's reboot ends that. `accepted`: the legs of
    `named` whose q_ref waits for the drives to be off."""
    now = s.clock.now()
    plain = [i for i in due if i not in named]
    held = [i for i in plain if st.drives[i] != "off"]
    _refused(s, held, now, why)
    for i in accepted:
        s.turns.attempts[i] = now
        s.turns.refused[i] = f"leg {i}: its whole turn is not sent, the drives were not released ({why})"
    return [i for i in plain if i not in held]


def _refused(s, legs: list[int], now: float, why: str) -> None:
    for i in legs:
        s.turns.boots.tried(i, now, why)
    if new := [i for i in legs if i not in s.turns.boots.handed()]:  # (one handed over: its words say why)
        s.log.add("reprobe_refused", legs=new, why=why)


def _named_picks(s, st, silent: list[int]):
    """(the silent legs the G474 names ambiguous at any age of its HEALTH, one Pick each whose retry is due). A named leg with no fresh HEALTH has no
    Δ: its pick is refused, never sent, and recover_then_reboot holds the leg (#1346)."""
    # no HEALTH since open: the ambiguity is unknown, and unknown is never clear (#1346, Boss ruling)
    unknown = not s.machine.health()
    named_all = {} if unknown else realturn.named_legs(s.machine)
    named = list(silent) if unknown else [i for i in silent if i in named_all]
    if not named:
        return named, []
    s.turns.gone |= set(
        range(len(st.q))
    )  # a shaft moved unpowered: a leg whole turns off reads inside the G474's window, unnamed (REAL 12-13, #751)
    delta = {i: d for i, d in named_all.items() if d is not None}
    return named, realturn.decide(s, s.turns, delta, named, s.clock.now())


class StillOn(LinkError):
    """The drives read on after two Releases and a Stop."""


def _reboot(s, st, legs: list[int], silent: list[int]) -> list[int]:
    """Each leg rebooted once, a try each (host/served/reboots.py) -> those the G474 rebooted. Its refusal of one is a try too, said when the leg is
    handed over; without the heartbeat (`st.back` None) no try is counted, so it is raised. A reboot the G474 does not answer is no try: it waits
    on a silent drive (NotReady: the note says why)."""
    rebooted = []
    for i in legs:
        try:
            s.machine.power("reboot", i)
        except (
            Unanswered
        ) as e:  # STATUS flows but the reboot goes unanswered: it waits on a silent drive (no motor power); a link
            # that dropped under it stays a LinkError (the board's silence, no_answer)
            raise NotReady(
                f"{e}; legs {silent} give no read: is the motor power on? (if it is, the note says what the G474 did with the command)",
                silent,
            ) from e
        except ValueError as e:
            if st.back is None:
                raise
            _refused(s, [i], s.clock.now(), str(e))
        else:
            s.turns.boots.tried(i, s.clock.now())
            rebooted.append(i)
    return rebooted


def _drives_off(s, off_wait: float) -> None:
    """Every drive off (StillOn if not within `off_wait` s): released, and a drive that refuses F3 0 (still running) is braked (Stop: F7, no
    coordinates) and released again."""
    for attempt in range(2):
        _release(s.machine)
        if _settled_off(s.machine, s.clock, off_wait):
            return
        if attempt == 1:
            raise StillOn(
                f"reprobe: the drives did not go off within {off_wait:g} s ({list(s.machine.status().drives)}; {s.machine.status().fault})"
            )
        s.log.add("reprobe_stop", drives=list(s.machine.status().drives), fault=s.machine.status().fault)
        _stop_if_on(s.machine)
        s.clock.sleep(0.3)  # (F7 brakes to rest in ~0.1 s: servo42d-model id3 §2)


def _stop_if_on(machine) -> None:
    """Stop, which with the machine off is nothing to brake, not a failure (12-06, REAL log: the G474's "stop: not while off" ended an open as an
    unnamed failure; the G474 reports the drive that reads on as off a moment later)."""
    try:
        machine.power("stop")
    except ValueError as e:
        if "not while off" not in str(e):
            raise


def _release(machine) -> None:
    """Release, taken at once at any pose (#678); with the machine off there is nothing to release, not a failure."""
    try:
        machine.power("release")
    except ValueError as e:
        if "not while off" not in str(
            e
        ):  # (the G474's word for: nothing to release; the caller judges the drives it reads)
            raise


def _settled_off(machine, clock, wait: float, hold: float = 0.5) -> bool:
    """Every drive off and the machine off for `hold` link s in a row, within `wait`: the G474 marks the drives off as it sends F3 0 and
    judges their 0x3A after (fw_power.c released), so a drive that refused reads off first, then on in a fault (bench 12-04). That
    judgment comes FW_RELEASE_AFTER + FW_SETTLE (0.06 s) after the Release, later while a read is older than FW_READ_FRESH (0.1 s:
    rechecked every 10 ms), so by 0.16 s with fresh reads; `hold` is three times that, nothing at an open."""
    end, since = clock.now() + wait, None
    while clock.now() < end:
        st = machine.status()
        if st.state == "off" and all(d == "off" for d in st.drives):
            since = clock.now() if since is None else since
            if clock.now() - since >= hold:
                return True
        else:
            since = None
            if st.state == "fault":
                return False
        clock.sleep(0.02)
    return False


def await_turns(s) -> bool:
    """A running session whose drives came back with a leg the G474 names ambiguous (a motor power-up over a shaft that moved while unpowered: no open
    comes) waits as an open does: only a waiting session looks for a whole turn (#751: on REAL a hub restart was the way). The keeper writes nothing
    meanwhile: its reference stays the pose before the gap. True: the session waits now."""
    if s.machine.lost is not None:
        return False
    named = realturn.named_legs(s.machine)
    st = s.machine.status()
    ambiguous = sorted(i for i in named if not np.isfinite(st.q[i]))
    if not ambiguous:
        return False
    s.turns = realturn.Turns()
    if s.keeper is not None:
        s.keeper.paused = True
    s.waiting = Waiting(
        _silent(st),
        f"the G474 names legs {ambiguous} ambiguous: their drives came back over a moved shaft",
        None,
        st.back is not None,
    )
    s.log.add("waiting_for_turns", legs=ambiguous, why=s.waiting.why)
    return True


def power_step(s) -> bool:
    """One look at a session whose drives gave no read (`s.waiting`): the reprobe again (release what came up enabled, reboot each silent leg), then
    whether every leg reads now. True once the session is ready: its open's remaining step (the keeper) is done, the fault the silent legs left is settled by a
    Stop, and it is drivable with no reopen.
    False: still waiting (a reboot the G474 does not answer is the drives still without power: the link stays up, it is not a loss)."""
    w = s.waiting
    if w is None:
        return True
    try:
        s.reprobe()
    except NotReady as e:
        s.waiting = Waiting(list(e.legs), str(e), w.finish, w.heartbeat)
        return False
    st = s.machine.status()
    with s.runner.lock:
        why = missing(st, s.host.enc, s.machine.lost)
    realturn.settle(
        s, s.turns, st
    )  # the legs that read again: checked against the camera's whole turn (host/served/realturn.py)
    refusals = realturn.said(s, s.turns, st)  # (said once per distinct reason, not per look)
    refusals += realturn.by_reason(tuple(s.turns.boots.words().values()))
    if (
        why or s.turns.bad or s.turns.unconfirmed
    ):  # a read the camera disagrees with, or one it has not confirmed, is no drive (host/served/realturn.py settle)
        s.waiting = Waiting(w.legs, "; ".join(why + refusals), w.finish, st.back is not None)
        return False
    if (
        st.state == "fault"
    ):  # the G474 keeps the fault of the legs that gave no reply after they read again: only a Stop clears it (it settles to stopped: fw_stop_settle,
        s.machine.power(
            "stop"
        )  # #276; a trip or a boot failure stays a fault). Brake and hold is never the wrong thing to ask. Enable, Release and Clear follow from stopped.
    realturn.seed_recovered(
        s, s.turns
    )  # a whole turn the host recovered and verified against the camera: the keeper's reference is the reads now
    s.turns = realturn.Turns()
    if (
        s.keeper is not None
    ):  # (before Enable may be asked: a G474 that lost its turns while the drives were off is held here)
        if w.finish is None:
            s.keeper.check()
            s.keeper.paused = False
        else:
            s.start_keeper(*w.finish)
    s.waiting = None
    s.log.add("drives_ready", legs=w.legs)
    jsonlog.event(
        _log,
        logging.INFO,
        "drives_ready",
        f"the motor power is back: every leg reads, the machine is drivable (it was waiting on legs {w.legs})",
    )
    return True
