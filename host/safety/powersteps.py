"""The way back to a machine that moves: which commands, in which order, from one instant (pure functions over host/safety/powerrules.py's View and
verdicts). The rules say whether an action goes; this says what to do next."""

from __future__ import annotations

from dataclasses import replace

from host.base.machines import QOK_ALL
from host.base.linkvocab import N
from host.safety.powerrules import (
    Ctx,
    View,
    WaitingLike,
    can_all,
    effective_waiting,
    held_code,
    reboot_can,
    verdict,
    wait_refusal,
)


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
    steps.extend(f"power reboot {leg}" for leg in reboot_can(at_rest, c, waiting, back)[1])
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
    """The way out of a doubt of the zeros or of a whole turn, every leg read; None: neither, or no camera step can be named."""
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
