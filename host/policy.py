"""Which of the pages' commands are special (hwc.serve's queue and lease ask this table), and which the session admits.

The queue, the lease and the refusals are hwc.serve's (inbox, lease, app); the Policy below is this machine's vocabulary:

- urgent: Stop and Release go around the queue, and what drove the machine before them is dropped (`DRIVES`);
- coalesced: a page's stream target and its sliders' ranges request: only the latest waits;
- free: every page's whoever holds the lease: Stop, a script's Stop, the disturbances' Stop all, a throw's
  `preview`, the sliders' `ranges`; a Pause (not a Resume) is every page's too;
- refusals repeat a sim command's `action` (the page routes the answer by it).

`admit_common` is the one check order both machines make before their own (the sim: its pause; the real machine: its device); the
sim's `admit` below is host/live.py's command gate (a pause, the TAKEN set). A refusal is `verbs.refusal` on either machine."""

from __future__ import annotations

from collections.abc import Callable

from hwc.serve.policy import Policy

from . import leasing, verbs

POLICY = verbs.policy_for("sim")  # derived from the verb table (host/verbtable.py; 12-verb-catalog.md)
DRIVES = POLICY.drives
refusal = verbs.refusal  # the one refusal shape (host/verbs.py), re-exported for the machines' callers

# The real machine's (host/served/reallive.py): the same queue and lease, a stricter table (Release needs the lease there, as here; Stop and a
# script's Stop are every page's; `claim` takes or renews the lease, host/served/realcmd.py). emu and real share it.
REAL_POLICY = verbs.policy_for("real")

# taken while paused (applied at once by the parked thread: no simulated time passes): the rows marked paused_ok (the timescale, the
# Pitcher's preview, an undisturb, Stop, Release, a script's Stop); the rest is refused (nothing moves to act on it).
TAKEN = verbs.taken("sim")
KINDS = verbs.message_types()  # every type of every kind: one not on the sim is refused by verbs.allowed, naming where it is
CERTIFY_S = 120.0  # s one certification call of a script's start may take (its trajectory's check, its way home: host/served/realscripts.py, each)
ACTED = "acted"  # admit's verdict for a Pause or Resume: done here, nothing queued

Device = Callable[[object, dict, object], "str | None"]  # (live, msg, its row) -> why it is refused here, or None


def admit_common(live, msg, page, kind: str, rig: str, policy: Policy, device: Device | None = None):
    """The checks both machines make before their own, in one order: a JSON object with a string type (and action); a type of KINDS;
    the verb on this kind and rig, and not a person's alone (`gui_only`); its bounds (verbs.check); `device` (the real machine: an absent
    G474 refuses the rows that need one); a claim takes the lease (leasing.admit_claim); the page must lead (leasing.leads).

    -> None: go on (the machine's own checks next). Else the verdict: False (refused: said to its page) or "claimed"."""
    k = msg.get("type") if isinstance(msg, dict) else None
    act = msg.get("action") if isinstance(msg, dict) else None
    if not isinstance(k, str) or not isinstance(act, (str, type(None))):
        what = type(msg).__name__ if not isinstance(msg, dict) else "an object without a string type and action"
        return _no(live, msg, page, kind, f"a command is a JSON object with a string type (and action), not {what}")
    if k not in KINDS:
        return _no(live, msg, page, kind, f"unknown command {k!r}")
    v = verbs.find(msg)
    if why := (verbs.allowed(v, kind, rig) or leasing.gui_refusal(live, msg, page)
               or (k == "claim" and v is None and f"claim: no action {act!r} (none, or take)")):
        return _no(live, msg, page, kind, why)
    try:
        verbs.check(v, msg)
    except ValueError as e:
        return _no(live, msg, page, kind, str(e))
    if device is not None and (why := device(live, msg, v)):
        return _no(live, msg, page, kind, why)
    if k == "claim":  # before the pause (D18): a claim moves nothing; the hub gives the page the lease (host/leasing.py)
        return leasing.admit_claim(live, msg, page)
    if not leasing.leads(live, msg, page, policy):
        return _no(live, msg, page, kind, leasing.not_leading(live, msg))
    return None


def admit(live, msg, page):
    """Whether a page's command goes to the sim's inbox (True), or ACTED: Pause and Resume act here, at once
    (the session thread may be parked); while paused only TAKEN goes (the caller pokes the gate), the rest is refused.
    A command is a JSON object with a string `type` of KINDS (and `action`, if any): anything else is refused here,
    before any set or comparison on the session thread takes it apart (and before it takes the lease: hwc.serve.lease)."""
    verdict = admit_common(live, msg, page, "sim", "platform", POLICY)
    if verdict is not None:
        return verdict
    gate, key = live.gate, POLICY.key(msg)  # (type, action): the action only for the types POLICY says have one
    if key in POLICY.pausing:
        if not isinstance(msg.get("on"), bool):
            return _no(live, msg, page, "sim", "on is true or false")
        if not msg["on"]:
            live.still = None  # a page joining from now on is not shown the paused frame
        gate.pause(msg["on"])
        return ACTED
    if gate.paused and key not in TAKEN:
        return _no(live, msg, page, "sim", "the simulation is paused: Resume first")
    return True


def _no(live, msg, page, kind: str, why: str) -> bool:
    """A refusal, said to its page (verbs.refusal: the one shape); False."""
    live._out(verbs.refusal(msg, why, page, kind))
    return False
