"""One rule set for power on every kind (sim, emu, real) and rig (platform, crank-level): pure functions of one instant.

`verdict(action, view, ctx)` answers whether the host lets `action` go to the machine, with a stable code and the message the
old guards said (tests match their substrings); `check` raises `Refused` (a ValueError: every `except ValueError` stays);
`can_all` is what the pages draw (frame.power_can). The View is built by host/safety/powerview.py alone. Stop is never refused
here (the firmware may answer "not while off"). The state sets are fw_power.c's (pinned by
tests/test_powerrules.py::test_state_sets_match_the_firmware); reboot's legs mirror firmware/g474/core/fw_power.c
fw_reboot. Order matters: the first rule that fails is the answer.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..link.fwcfg import const
from ..link.wiremsg import ACTIONS, N, QOK_ALL
from host.refused import Refused  # the one refusal (host/refused.py)

REST = const("REST")  # rad/s of crank: at rest, for a release (the firmware's, fw_cfg.h)

STATES = {"enable": ("off", "stopped"), "release": ("on", "stopped", "fault"),
          "clear": ("fault", "off"), "reboot": ("off", "fault")}  # stop: never refused by the host
READS_MAX_AGE = 0.25  # s: encoder reads older than this are not a pose to judge a release by
RELEASE_TILT = 5.0  # deg of roll/pitch above which a platform is not released (it falls: 1.0 fell 65 mm from 23°)
PLATFORM, CRANK = "platform", "crank-level"
SERVED = ("emu", "real")  # the machines over a link (host/verbs.py SERVED)
HINT = "Go home first, or force it with a hand on the plate"
# the release refusals `force` overrides (a person's, hand on the plate: U3): each says HINT; hello.powerForceable (web/control/power.js Force…)
RELEASE_GUARD = frozenset({"pose_unknown", "qok_bad", "reads_none", "reads_stale", "tilted"})


@dataclass(frozen=True)
class View:
    """One instant of what the rules read (host/safety/powerview.py builds it)."""
    state: str
    drives: tuple = ()
    clearable: bool = False
    qok: int = QOK_ALL
    link_lost: str | None = None  # the link's loss (RealMachine.lost)
    pose_lost: str | None = None  # why the encoders give no pose (Host.lost)
    reads_age: float | None = None  # s, the oldest leg's read; None: the reads give no pose
    tilt: float | None = None  # deg, max(|roll|, |pitch|) of the pose the reads give
    cranks_known: bool = True  # every leg's read angle finite (the crank-level rig's pose)
    host_dead: str | None = None  # the tick (runner.failed) or the legs loop died
    crank_speed: float | None = None  # rad/s, the fastest crank of the reads (Host.enc.qd); None: no reads
    held: str | None = None  # the machine's Enable hold (RealMachine.hold_enable: a continuity or journal hold, `cal_pending: …`)


@dataclass(frozen=True)
class Ctx:
    kind: str  # "sim" | "emu" | "real"
    rig: str = PLATFORM
    force: bool = False
    leg: int | None = None


@dataclass(frozen=True)
class Verdict:
    ok: bool
    code: str
    message: str = ""
    hint: str = ""




WORDS = {  # code -> the static text the pages show for a refusal drawn from the frame (hello.powerWords)
    "unknown_action": "not a power action", "force_release_only": "force overrides the release guard only",
    "not_on_kind": "the simulated machine's firmware model has no reboot", "host_dead": "the host's tick died: restart the server",
    "state_not_allowed": "not in this state", "tripped": "legs are tripped (0x3E): Clear first",
    "pose_unknown": "the platform's pose is unknown", "cal_pending": "a leg's whole turn is in doubt: re-zero before Enable",
    "qok_bad": "legs have no valid position (STATUS.qok)",
    "reads_none": "the encoders give no pose yet", "reads_stale": "the encoder reads are old",
    "tilted": f"the platform is tilted past {RELEASE_TILT:g}°: it would fall",
    "moving": "the platform is moving (stop, let it come to rest)",
    "not_clearable": "no drive is tripped",
    "needs_leg": "power reboot needs a leg 0-5", "nothing_to_reboot": "no leg is disabled with an unknown crank angle",
}


def _no(code: str, message: str, hint: str = "") -> Verdict:
    return Verdict(False, code, message, hint)


def _bad_legs(qok: int) -> list[int]:
    return [i for i in range(N) if not qok >> i & 1]


def verdict(action: str, v: View, c: Ctx) -> Verdict:
    machine, platform = c.kind in SERVED, c.rig == PLATFORM
    if action not in ACTIONS:
        return _no("unknown_action", f"power {action!r}: one of {', '.join(ACTIONS)}")
    if c.force and action != "release":
        return _no("force_release_only", f"power {action} force: force overrides the release guard only")
    if action == "stop":
        return Verdict(True, "ok")
    if action == "reboot" and c.kind == "sim":
        return _no("not_on_kind", "reboot: the simulated machine's firmware model has no reboot (emu or real only)")
    if action == "enable" and v.host_dead:
        return _no("host_dead", f"enable: the host's tick died ({v.host_dead}): restart the server")
    if v.state not in STATES[action]:
        return _no("state_not_allowed", f"{action}: not while {v.state}")
    if action in ("enable", "release") and v.state != "fault" and v.crank_speed is not None and v.crank_speed > REST:
        # the firmware's own refusal (fw_power.c at_rest; force or not), drawn before it is pressed: the page
        # showed Release after a Stop while the platform still settled, and the firmware refused it (11-30)
        return _no("moving", f"{action}: the platform is moving (stop, let it come to rest)")
    if action == "enable":
        if v.held:  # drawn before it is pressed (RealMachine.power refuses it too): a leg a whole turn off is drawn where it is not
            return _no("cal_pending", f"enable: {v.held}", "fix the whole turns first: cal zero --source manual|landing (host/cal/rezero.py)")
        if tripped := [i for i, d in enumerate(v.drives) if d == "tripped"]:
            return _no("tripped", f"enable: legs {tripped} are tripped (0x3E): Clear first")
        if platform and v.pose_lost:
            return _no("pose_unknown", f"not while the pose is unknown: {v.pose_lost}")
        if machine and v.qok != QOK_ALL:
            return _no("qok_bad", f"enable: legs {_bad_legs(v.qok)} have no valid position after a reset (STATUS.qok {v.qok:#04x}): the "
                                  "platform's pose is unknown; Stop, support it, Release, then `power reboot <leg>` for each of those legs")
    if action == "release" and not c.force:
        if (why := v.link_lost or (v.pose_lost if platform else None)) or not (platform or v.cranks_known):
            return _no("pose_unknown", f"release: the platform's pose is unknown ({why or 'a leg has no crank angle'}): it may be "
                                       f"tilted and would fall. {HINT}", HINT)
        if machine and v.qok != QOK_ALL:
            return _no("qok_bad", f"release: legs {_bad_legs(v.qok)} have no valid position (STATUS.qok {v.qok:#04x}), so the platform's "
                                  f"pose is unknown and it may be tilted. {HINT}", HINT)
        if v.reads_age is None:
            return _no("reads_none", f"release: the encoders give no pose yet, so the tilt is unknown. {HINT}", HINT)
        if v.reads_age > READS_MAX_AGE:
            return _no("reads_stale", f"release: the encoder reads are {v.reads_age * 1e3:.0f} ms old, the tilt is unknown. {HINT}", HINT)
        if platform and v.tilt is not None and v.tilt > RELEASE_TILT:
            return _no("tilted", f"release: the platform is tilted {v.tilt:.1f}° (> {RELEASE_TILT}°): it would fall. {HINT}", HINT)
    if action == "clear" and not v.clearable:
        return _no("not_clearable", "clear: no drive is tripped: Release, then Enable")
    if action == "reboot" and (c.leg is None or not 0 <= c.leg < N):
        return _no("needs_leg", "power reboot needs a leg 0-5")
    return Verdict(True, "ok")


def check(action: str, v: View, c: Ctx) -> None:
    """Raise Refused (a ValueError with `.code`) unless the rules let `action` go."""
    if not (r := verdict(action, v, c)).ok:
        raise Refused(r.message, code=r.code)


def forceable(r: Verdict) -> bool:
    """Whether a release refused with `r` may be forced (its code is the release guard's, RELEASE_GUARD)."""
    return not r.ok and r.code in RELEASE_GUARD


def reboot_legs(v: View) -> list[int]:
    """The legs a reboot would take now (fw_power.c fw_reboot): off or fault, the leg's angle unknown (qok bit 0), its drive off."""
    if v.state not in STATES["reboot"]:
        return []
    return [i for i in range(N) if not v.qok >> i & 1 and (i >= len(v.drives) or v.drives[i] == "off")]


def can_all(v: View, c: Ctx) -> dict[str, dict]:
    """Every action's verdict now, for the pages (frame.power_can; host/hostframe.py encodes it as codes)."""
    out = {}
    for a in ("enable", "release", "clear"):
        r = verdict(a, v, Ctx(c.kind, c.rig))
        out[a] = {"ok": r.ok, "code": r.code, "message": r.message, **({"forceable": forceable(r)} if a == "release" else {})}
    r = verdict("reboot", v, Ctx(c.kind, c.rig, leg=0))
    legs = reboot_legs(v) if r.ok or r.code == "needs_leg" else []
    if r.ok and not legs:
        r = _no("nothing_to_reboot", "reboot: no leg is disabled with an unknown crank angle")
    out["reboot"] = {"ok": r.ok, "code": r.code, "message": r.message, "legs": legs}
    out["stop"] = {"ok": True, "code": "ok", "message": ""}
    return out
