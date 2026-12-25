"""One rule set for power on every kind (sim, emu, real): pure functions of one instant.

`verdict(action, view, ctx)` answers whether the host lets `action` go to the machine, with a stable code and the message the
old guards said (tests match their substrings); `check` raises `Refused` (a ValueError: every `except ValueError` stays);
`can_all` is what the pages draw (frame.power_can). The View is built by host/safety/powerview.py alone. `wait_refusal` is the turn-wait
rule (host/served/realreprobe.py's Waiting): the session's power path and `can_all` both ask it, so the page never offers a verb the hub
refuses while a wait holds. The state sets are fw_power.c's (pinned by
tests/test_powerrules.py::test_state_sets_match_the_firmware); reboot's legs mirror firmware/g474/core/fw_power.c
fw_reboot. Order matters: the first rule that fails is the answer.

Who may Stop and Release, and when each is refused (the one statement: CLAUDE.md, the docs and the verb table's summaries follow it):
- Stop is every page's, in any state: the hub refuses it only with no G474 connected (`no_device`, host/served/realcmd.py: nothing to
  brake). With the drives off the firmware has nothing to brake either, and the call is a success.
- Release is safe at any pose, and the lease holder's: refused like any driving verb while another page leads or another holds the bench,
  and by a hold of scope `motion` (host/session/leasing.py, verbtable.BENCH_ONLY). Then by `verdict`: only in STATES["release"], and outside
  a fault not while a crank moves (`moving`, asked again for a moment first: Session.drive_power). With the drives or their supply off
  already it is a success that sends nothing (`check`).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Protocol

from host.base.fwcfg import const
from host.base.linkvocab import ACTIONS, MOVING, N
from host.base.fwcfg import QOK_ALL
from host.base.refused import Refused  # the one refusal (host/base/refused.py)
from host.machine.machine import enable_held_by_motion_only  # the one classification of motion-only holds (#1559)

REST = const("REST")  # rad/s of crank: at rest, for a release (the firmware's, fw_cfg.h)

STATES: dict[str, tuple[str, ...]] = {
    "enable": (
        "off",
        "stopped",
        "fault",
    ),  # from a fault it resumes where the plate stands, the drives never released (#953)
    "release": ("on", "stopped", "fault"),
    "clear": ("fault", "off"),
    "reboot": ("off", "fault"),
    "inject": (
        "on",
    ),  # a fault with nothing wrong, to rehearse the way out of one (#953): the machine on and at rest (the firmware's own rule, fw_power.c power_inject)
}  # stop: never refused by the host
# No release guard on the pose (user, 12-01): released at any pose the machine reaches, 2.0's 16:1 gearbox holds the plate by its own
# friction or lets it sink a little; the 5° tilt guard was 1.0's (no gearbox: it fell 65 mm from 23°), carried over by mistake. The
# firmware asks no confirmation either, over legs of unknown height too (#678); outside a fault it still refuses a release while a crank moves (`moving`).


@dataclass(frozen=True)
class View:
    """One instant of what the rules read (host/safety/powerview.py builds it)."""

    state: str
    drives: tuple[str, ...] = ()
    clearable: bool = False
    qok: int = QOK_ALL
    pose_lost: str | None = None  # why the encoders give no pose (Host.lost)
    host_dead: str | None = None  # the tick (runner.failed) or the legs loop died
    crank_speed: float | None = (
        None  # rad/s, the fastest crank of the reads (powerview.fastest_crank; inf: a leg read once, its speed not known yet); None: no reads
    )
    unread: tuple[
        int, ...
    ] = ()  # the legs with no valid encoder read (all of them: the drives' supply is off, host/safety/boardstate.py no_motor_power)
    held: str | None = (
        None  # the machine's Enable hold (RtMachine.hold_enable): `turn_doubt: …` (host/safety/lastpose.py) or `cal_pending: …` (the journal)
    )
    motor: str | None = (
        None  # the motor supply switch as the G474's last HEALTH says (host/machine/motorsupply.py): 'on' / 'off'; None: no switch to tell
    )
    link: str | None = None  # why the link to the machine is down (MachineView.lost), None: up
    recal: tuple[int, ...] | None = (
        None  # the legs a re-zero would name (those the keeper doubts; empty: not known, all), None: none can be made
    )
    doubted: bool = False  # the zeros are doubted (the machine's zeros_unverified)
    injected: bool = False  # a live test's doubt of them (its zeros_injected)
    slipped: bool = False  # the doubt names the legs the camera saw slip

    @property
    def reads_all(self) -> bool:
        """STATUS came and every leg reads (an 'unknown' View carries no reads, so it does not count)."""
        return self.state != "unknown" and not self.unread


class WaitingLike(Protocol):
    """What wait_refusal reads off a turn wait (host/served/realreprobe.py Waiting, structurally): the legs it holds and why it waits."""

    legs: list[int]
    why: str


@dataclass(frozen=True)
class Ctx:
    kind: str  # "emu" | "real"
    leg: int | None = None
    back: tuple[int, ...] | None = (
        None  # the legs whose drive answers and that have no angle (the G474's Status.back), for a reboot; None: it does not report them
    )


@dataclass(frozen=True)
class Verdict:
    ok: bool
    code: str
    message: str = ""
    hint: str = ""


WORDS = {  # code -> the few plain words the pages show for a refusal drawn from the frame (hello.powerWords); the message is the CLI's
    "unknown_action": "Not available",
    "host_dead": "Controller stopped",
    "link_down": "Machine disconnected",
    "state_not_allowed": "Not possible now",
    "tripped": "Clear first",
    "pose_unknown": "Calibrate first",
    "turn_doubt": "Calibrate first",
    "rotation_alarm": "Clear the warning first",
    "cal_pending": "Controller needs a restart",
    "no_motor_power": "Motors not responding",
    "supply_off": "Turn the motors on first",
    "drives_off": "Release first",
    "qok_bad": "Calibrate first",
    "moving": "Still moving",
    "not_clearable": "Nothing to clear",
    "needs_leg": "Not available",
    "nothing_to_reboot": "Not needed",
}


# an Enable hold's code is its message's prefix: the whole-turn keeper's (host/safety/lastpose.py) or the calibration journal's
# (host/calrun/rezero.py, calwrites.py); a hold that names neither is the journal's, the stricter way out
HELD_HINTS = {
    "turn_doubt": "`cal recalibrate`: the camera reads the plate, the machine goes home slowly and the zeros are written there",
    "rotation_alarm": "`cal dismiss` if the machine itself was turned or bumped (nothing moves, no zero is written); otherwise a crank slipped: `cal recalibrate`.",
    "cal_pending": "restart the server: its open reconciles the journal (host/calrun/reconcile.py; still held: the log says why it could not)",
}


def held_code(held: str) -> str:
    code = held.split(":", 1)[0]
    return code if code in HELD_HINTS else "cal_pending"


def _no(code: str, message: str, hint: str = "") -> Verdict:
    return Verdict(False, code, message, hint)


def _bad_legs(qok: int) -> list[int]:
    return [i for i in range(N) if not qok >> i & 1]


def _enable_no(v: View) -> Verdict | None:
    """The refusals of Enable that the reads decide, in order (None: none of them)."""
    # Why: a motion-only hold (a turn doubt) refuses motion, not Enable; the drives hold where they read. Same classification as check_enable.
    if v.held and not enable_held_by_motion_only(v.held):
        code = held_code(v.held)
        return _no(code, f"enable: {v.held}", HELD_HINTS[code])
    if tripped := [i for i, d in enumerate(v.drives) if d == "tripped"]:
        return _no("tripped", f"enable: legs {tripped} are tripped (0x3E): Clear first")
    if v.state == "fault" and (
        off := [i for i, d in enumerate(v.drives) if d != "on"]
    ):  # (a fault resumes drives that are still enabled, #953)
        return _no("drives_off", f"enable: legs {off} are disabled (a fault dropped them): Release, then Enable")
    if (
        len(v.unread) == N
    ):  # (before the position: no drive gives a read, the motor supply: the host reboots them by itself, nothing for a person to do; fewer legs
        # are a reset drive's: qok_bad below says what to do)
        return _no(
            "no_motor_power",
            "enable: no drive gives an encoder read (is the motor power on?): the host asks them again by itself",
        )
    if v.pose_lost:
        return _no("pose_unknown", f"not while the pose is unknown: {v.pose_lost}")
    if v.qok != QOK_ALL:
        return _no(
            "qok_bad",
            f"enable: legs {_bad_legs(v.qok)} have no valid position after a reset (STATUS.qok {v.qok:#04x}): the "
            "platform's pose is unknown; Stop, Release, then `power reboot <leg>` for each of those legs",
        )
    return None


def _unreachable_no(action: str, v: View) -> Verdict | None:
    """The refusals no state of the machine lifts: a dead host (Enable), a link that is down (the state the rules would judge is the last one
    heard). A release is not guarded by the host (user, 12-01): the machine refuses it itself while the link is down."""
    if action == "enable" and v.host_dead:
        return _no("host_dead", f"enable: the host's tick died ({v.host_dead}): restart the server")
    if v.link is not None and action != "release":
        return _no("link_down", f"{action}: the link is down ({v.link}): the host reconnects by itself")
    return None


def supply_off(v: View) -> bool:
    """The motor supply is switched off and no drive is held or tripped: the switch is the one way on, and no power verb reaches a drive. (A drive
    still on or tripped: the G474 takes no supply ON before it is released or cleared, #865, so those verbs keep their own rules. A leg with a valid
    position: a G474 that rebooted says `off` while something else feeds the drives, and what it reads, a turn in doubt first, is what matters. A link that is down: the switch is the last one heard, so nothing is
    known to be off.)"""
    return v.link is None and v.motor == "off" and v.qok == 0 and not {"on", "tripped"} & set(v.drives)


def wait_refusal(
    action: str,
    waiting: WaitingLike | None,
    leg: int | None = None,
    back: tuple[int, ...] | None = None,
    reads_all: bool = False,
) -> Verdict | None:
    """The turn-wait refusal of `action` while `waiting` (host/served/realreprobe.py Waiting: `.legs`, `.why`) is set; None: the wait lets it
    go. A release goes (the wait's own reprobe also releases, and a release leaves the wait in place); an Enable with
    every leg reading (`reads_all`) goes, the turn proof then deciding motion (Session.require_on); a reboot of a leg whose drive answers
    (`back`: the G474's Status.back) goes. Every other action, a reboot without its leg or without the heartbeat report included, is refused.
    The one predicate: Session.power_rules raises it (host/served/realreprobe.py refuse_while_waiting) and can_all draws it."""
    if waiting is None:
        return None
    if action == "release" or (action == "enable" and reads_all):
        return None
    if not (action == "reboot" and leg is not None and back is not None and leg in back):
        return _no(
            "no_motor_power",
            f"{action}: not while the wait holds legs {waiting.legs} (no encoder read, or no camera confirmation of their turn yet: {waiting.why}); "
            "the host looks again by itself, `power stop` is taken",
        )
    return None


def effective_waiting(v: View, waiting: WaitingLike | None) -> WaitingLike | None:
    """The wait the rules judge by: none while the link is down or the supply is switched off, which the verdicts name as such instead of as
    the wait (the session's power path and the frame's can-list read it the same way)."""
    return None if waiting is None or v.link is not None or supply_off(v) else waiting


def _moving(action: str, v: View) -> bool:
    """The platform moves too fast for the firmware to take Enable, Release or Inject (fw_power.c at_rest); a release out of a fault is taken at any speed."""
    if action not in ("enable", "release", "inject") or (action == "release" and v.state == "fault"):
        return False
    return v.crank_speed is not None and v.crank_speed > REST


def verdict(action: str, v: View, c: Ctx) -> Verdict:
    if action not in ACTIONS:
        return _no("unknown_action", f"power {action!r}: one of {', '.join(ACTIONS)}")
    if action == "stop":
        return Verdict(True, "ok")
    if (no := _unreachable_no(action, v)) is not None:
        return no
    if supply_off(v) and action in ("enable", "release", "clear", "reboot"):
        return _no(
            "supply_off",
            f"{action}: the motor supply is off: `power motor on` first (the drives boot by themselves in about 3 s)",
        )
    if v.state not in STATES[action]:
        return _no("state_not_allowed", f"{action}: not while {v.state}")
    if _moving(action, v):
        # the firmware's own refusal (fw_power.c at_rest), drawn before it is pressed: the page
        # showed Release after a Stop while the platform still settled, and the firmware refused it (11-30)
        return _no("moving", f"{action}: {MOVING}")
    if action == "enable" and (no := _enable_no(v)) is not None:
        return no
    if action == "clear" and not v.clearable:
        return _no("not_clearable", "clear: no drive is tripped: Release, then Enable")
    return (_reboot_no(v, c) if action == "reboot" else None) or Verdict(True, "ok")


def _reboot_no(v: View, c: Ctx) -> Verdict | None:
    """The refusals of a reboot that its leg decides: none named, or one with no angle whose drive does not answer (#2026). A leg whose angle is known
    is the G474's to refuse, in its own words."""
    if c.leg is None or not 0 <= c.leg < N:
        return _no("needs_leg", "power reboot needs a leg 0-5")
    # Why: the G474 takes the reboot of a silent drive and answers ok, and nothing comes of it
    if c.back is not None and c.leg not in c.back and not v.qok >> c.leg & 1:
        return _no(
            "no_motor_power",
            f"reboot: leg {c.leg}'s drive does not answer (no motor power, its CAN cable, or its last reboot still under way): a reboot would "
            "change nothing. The G474 asks it twice a second, and `next` names its reboot once it answers",
        )
    return None


def next_steps(v: View, c: Ctx, waiting: WaitingLike | None = None, back: tuple[int, ...] | None = None) -> list[str]:
    """The commands that lead from this instant back to a machine that moves, in order: the one owner of that list (#626).

    Something no power verb mends stands first and alone (_only_step): a link that is down (none), a supply switched off (`power motor on`; `power
    clear` before it while a drive is tripped, #865), a silent drive in a fault (`power motor off`), the rotation alarm, a doubt of the zeros or of a
    whole turn. Else the power verbs: clear, reboot (each leg with no angle whose drive answers, `back`: the G474's Status.back, the legs can_all
    offers), enable (a fault is resumed with the drives kept on, #953), release (the explicit option after it, the one way on from stopped when
    Enable is refused), and an Enable that only that release opens, marked `once off`. A platform still moving (the brake's settle after a Stop) has
    the steps it will have at rest, those refused until then marked `once at rest` (#714). While a turn wait holds (`waiting`) the power steps are
    only the ones it lets go (wait_refusal, through can_all)."""
    waiting = effective_waiting(v, waiting)
    if (only := _only_step(v, c, waiting, back)) is not None:
        return only
    at_rest = replace(v, crank_speed=None)
    can = can_all(at_rest, c, waiting, back)
    steps: list[str] = []
    if can["clear"]["ok"]:
        steps.append("power clear")
    steps.extend(f"power reboot {leg}" for leg in _reboot_can(at_rest, c, waiting, back)[1])
    # (a fault is resumed by Enable with the drives kept on, #953; a release ends it, the explicit option after it, and the one way on from stopped when
    # Enable is refused: a leg with no angle is rebooted only from off or fault)
    if can["enable"]["ok"]:
        steps.append("power enable")
    if can["release"]["ok"] and _offer_release(v, c, can_enable=bool(can["enable"]["ok"])):
        steps.append("power release")
    if (
        not can["enable"]["ok"]
        and wait_refusal("enable", waiting, reads_all=v.reads_all) is None
        and v.state == "fault"
        and verdict("enable", replace(at_rest, state="off", drives=("off",) * len(v.drives)), Ctx(c.kind)).ok
    ):
        steps.append("power enable (once off)")
    return [_when(x, v, c) for x in steps]


def _offer_release(v: View, c: Ctx, *, can_enable: bool) -> bool:
    if v.state == "fault":
        return True
    if v.state == "stopped":
        return not can_enable
    return c.kind == "emu" and v.state == "on" and v.held is not None and held_code(v.held) == "turn_doubt"


def _only_step(v: View, c: Ctx, waiting: WaitingLike | None, back: tuple[int, ...] | None) -> list[str] | None:
    """The steps while something no power verb mends stands in the way; None: the power verbs lead back. A link that is down has none: the
    machine takes nothing but a Stop until the host has reconnected, which it does by itself (#730)."""
    if v.link is not None:
        return []
    if (supply := _supply_step(v, c, waiting, back)) is not None:
        return supply
    if _rotation_alarmed(v):
        return [*(["cal recalibrate"] if v.recal is not None else []), *([] if v.slipped else ["cal dismiss"])]
    if v.injected and not v.doubted:
        return ["cal zeros-clear"]
    return _zeros_step(v, c)


def _supply_step(v: View, c: Ctx, waiting: WaitingLike | None, back: tuple[int, ...] | None) -> list[str] | None:
    """The motor supply's step: on while it is switched off, off while a drive is silent in a fault; None: the supply is not what is wrong."""
    if v.motor == "off" and "on" not in v.drives:
        # (the G474 takes no supply ON while it holds any drive, a tripped one too: fw_app.c holds_a_drive, #865)
        return (
            ["power clear"]
            if (
                "tripped" in v.drives
                and verdict("clear", v, c).ok
                and wait_refusal("clear", waiting, reads_all=v.reads_all) is None
            )
            else ["power motor on"]
        )
    # Why: a release out of this fault is refused or faults again; only a supply cycle reaches a drive that does not answer (#2043)
    silent = back is not None and any(not v.qok >> i & 1 and i not in back for i in range(N))
    if silent and v.state == "fault" and v.motor != "off" and waiting is None:
        return ["power motor off"]
    return None


def _rotation_alarmed(v: View) -> bool:
    """Every leg reads, off, stopped or on, and what holds the machine is the rotation alarm."""
    if v.state not in ("off", "stopped", "on") or v.qok != QOK_ALL or not v.reads_all:
        return False
    return bool(v.held) and held_code(v.held) == "rotation_alarm"


def _turn_doubted(v: View) -> bool:
    """A whole turn is doubted: the hold says so, or with no hold the cranks at rest fit no pose."""
    if v.held:
        return held_code(v.held) == "turn_doubt"
    return v.state in ("off", "stopped") and v.pose_lost is not None


def _zeros_step(v: View, c: Ctx) -> list[str] | None:
    """The way out of a real doubt of the zeros or of a whole turn, every leg read; None: neither, or no camera step can be named."""
    if v.state not in ("on", "off", "stopped", "fault") or v.qok != QOK_ALL or v.unread:
        return None
    if v.held and held_code(v.held) == "cal_pending":  # (the journal's: every re-zero waits for the server's restart)
        return None
    turns = _turn_doubted(v)
    if c.kind == "emu":  # Why: calrun.recalibrate refuses an emulated camera
        step = "cal vision-apply" if v.recal is not None else "sim reset"
        return [step] if turns and v.state in ("off", "stopped") else None
    return ["cal recalibrate"] if v.recal is not None and (turns or v.doubted) else None


def _when(step: str, v: View, c: Ctx) -> str:
    """`step` as `next` says it: marked `once at rest` while the platform's motion is what refuses it."""
    if step in ("power release", "power enable") and verdict(step.split()[1], v, c).code == "moving":
        return f"{step} (once at rest)"
    return step


def check(action: str, v: View, c: Ctx) -> bool:
    """Raise Refused (a ValueError with `.code`) unless the rules let `action` go. -> True: there is nothing to do and nothing is sent (a release
    while off, or with the motor supply off, is what it asks for already: the verb is idempotent, so a recovery path that releases blind never gets stuck); False: go."""
    if not (r := verdict(action, v, c)).ok:
        if action == "release" and (r.code == "supply_off" or (r.code == "state_not_allowed" and v.state == "off")):
            return True
        raise Refused(r.message, code=r.code)
    return False


def reboot_legs(v: View) -> list[int]:
    """The legs a reboot would take now (fw_power.c fw_reboot): off or fault, the leg's angle unknown (qok bit 0), its drive off."""
    if v.state not in STATES["reboot"]:
        return []
    return [i for i in range(N) if not v.qok >> i & 1 and (i >= len(v.drives) or v.drives[i] == "off")]


def can_all(
    v: View, c: Ctx, waiting: WaitingLike | None = None, back: tuple[int, ...] | None = None
) -> dict[str, dict[str, object]]:
    """Every action's verdict now, for the pages (frame.power_can; host/session/hostframe.py encodes it as codes). While a turn wait holds
    (`waiting`), the wait's refusal is the verdict (wait_refusal, the predicate Session.power_rules raises): the page offers nothing the hub
    will refuse. Release and Stop are never refused by the wait and stay offered. Reboot is judged leg by leg (_reboot_can), by the drives that
    answer (`back`: the G474's Status.back): ok only with a leg in `legs`."""
    waiting = effective_waiting(v, waiting)
    out: dict[str, dict[str, object]] = {}
    for a in ("enable", "release", "clear"):
        r = wait_refusal(a, waiting, reads_all=v.reads_all) or verdict(a, v, Ctx(c.kind))
        out[a] = {"ok": r.ok, "code": r.code, "message": r.message}
    r, legs = _reboot_can(v, c, waiting, back)
    out["reboot"] = {"ok": r.ok, "code": r.code, "message": r.message, "legs": legs}
    out["stop"] = {"ok": True, "code": "ok", "message": ""}
    return out


def _reboot_can(
    v: View, c: Ctx, waiting: WaitingLike | None, back: tuple[int, ...] | None
) -> tuple[Verdict, list[int]]:
    """(reboot's verdict now, the legs it offers): each leg a reboot would take (reboot_legs) that the hub takes (_reboot_refusal, `waiting` as
    effective_waiting gives it). Ok iff a leg is offered; with none offered, the first such leg's refusal; with no such leg, the rules' own
    refusal, else nothing_to_reboot (the wait is not what stands in the way). can_all's reboot entry and next_steps' reboots both come from
    here, so `next` never names a leg the can-list leaves out."""
    refusals = {i: _reboot_refusal(v, c, waiting, back, i) for i in reboot_legs(v)}
    if offered := [i for i, r in refusals.items() if r is None]:
        return Verdict(True, "ok"), offered
    if refused := [r for r in refusals.values() if r is not None]:
        return refused[0], []
    r = verdict("reboot", v, Ctx(c.kind))
    if r.code == "needs_leg":  # every rule but the leg lets it go
        r = _no("nothing_to_reboot", "reboot: no leg is disabled with an unknown crank angle")
    return r, []


def _reboot_refusal(
    v: View, c: Ctx, waiting: WaitingLike | None, back: tuple[int, ...] | None, leg: int
) -> Verdict | None:
    """The hub's refusal of `power reboot <leg>` in Session.power_rules' order (the wait's, then the rules'); None: it goes."""
    r = wait_refusal("reboot", waiting, leg=leg, back=back, reads_all=v.reads_all) or verdict(
        "reboot", v, Ctx(c.kind, leg=leg, back=back)
    )
    return None if r.ok else r
