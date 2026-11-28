"""Which of the pages' commands are special (hwc.serve's queue and lease ask this table), and which the session admits.

The queue, the lease and the refusals are hwc.serve's (inbox, lease, app); the Policy below is this machine's vocabulary:

- urgent: Stop and Release go around the queue, and what drove the machine before them is dropped (`DRIVES`);
- coalesced: a page's stream target and its sliders' ranges request: only the latest waits;
- free: every page's whoever holds the lease: Stop, a script's Stop, the disturbances' Stop all, a throw's
  `preview`, the sliders' `ranges`; a Pause (not a Resume) is every page's too;
- refusals repeat a sim command's `action` (the page routes the answer by it).

`admit` is the session's gate on a command (host/live.py command): a known kind, not refused for a pause."""

from __future__ import annotations

from hwc.serve.inbox import refusal as _refusal

from . import verbs

POLICY = verbs.policy_for("sim")  # derived from the verb table (host/verbtable.py; 12-verb-catalog.md)
DRIVES = POLICY.drives

# The real machine's (host/reallive.py): the same queue and lease, a stricter table (Release needs the lease there, as here; Stop and a
# script's Stop are every page's; `claim` takes or renews the lease, host/realcmd.py). emu and real share it.
REAL_POLICY = verbs.policy_for("real")


def refusal(msg, message: str, to=None) -> dict:
    """A refused command's answer to its page: re its type, and a sim's action (the page routes by it)."""
    return _refusal(msg, message, to, POLICY)


# taken while paused (applied at once by the parked thread: no simulated time passes): the rows marked paused_ok (the timescale, the
# Pitcher's preview, an undisturb, Stop, Release, a script's Stop); the rest is refused (nothing moves to act on it).
TAKEN = verbs.taken("sim")
KINDS = verbs.message_types()  # every type of every kind: one not on the sim is refused by verbs.allowed, naming where it is
CERTIFY_S = 120.0  # s one certification call of a script's start may take (its trajectory's check, its way home: host/realscripts.py LIMIT, each)
ACTED = "acted"  # admit's verdict for a Pause or Resume: done here, nothing queued


def admit(live, msg, page) -> bool | str:
    """Whether a page's command goes to the session's inbox (True), or ACTED: Pause and Resume act here, at once
    (the session thread may be parked); while paused only TAKEN goes (the caller pokes the gate), the rest is refused.
    A command is a JSON object with a string `type` of KINDS (and `action`, if any): anything else is refused here,
    before any set or comparison on the session thread takes it apart (and before it takes the lease: hwc.serve.lease)."""
    kind = msg.get("type") if isinstance(msg, dict) else None
    act = msg.get("action") if isinstance(msg, dict) else None
    if not isinstance(kind, str) or not isinstance(act, (str, type(None))):
        what = type(msg).__name__ if not isinstance(msg, dict) else "an object without a string type and action"
        live._out({"type": "refused", "to": page, "re": None,
                   "message": f"a command is a JSON object with a string type (and action), not {what}"})
        return False
    if kind not in KINDS:
        live._out({"type": "refused", "to": page, "re": kind, "message": f"unknown command {kind!r}"})
        return False
    if why := verbs.allowed(verbs.find(msg), "sim", "platform"):
        live._out({"type": "refused", "to": page, "re": kind, **({"action": act} if kind in POLICY.refusal_action else {}), "message": why})
        return False
    gate, key = live.gate, POLICY.key(msg)  # (type, action): the action only for the types POLICY says have one
    if key in POLICY.pausing:
        if not isinstance(msg.get("on"), bool):
            live._out({"type": "refused", "to": page, "re": "sim", "action": act, "message": "pause: on is true or false"})
        else:
            if not msg["on"]:
                live.still = None  # a page joining from now on is not shown the paused frame
            gate.pause(msg["on"])
            return ACTED
        return False
    if gate.paused and key not in TAKEN:
        live._out({"type": "refused", "to": page, "re": kind, **({"action": act} if kind in POLICY.refusal_action else {}),
                   "message": "the simulation is paused: Resume first"})
        return False
    return True
