"""Which of the pages' commands are special (hwc.serve's queue and lease ask this table), and which the session admits.

The queue, the lease and the refusals are hwc.serve's (inbox, lease, app); the Policy below is this machine's vocabulary:

- urgent: Stop and Release go around the queue, and what drove the machine before them is dropped (`DRIVES`);
- coalesced: a page's stream target and its sliders' ranges request: only the latest waits;
- free: every page's whoever holds the lease (the verb table's `lease="free"`): Stop, a script's Stop, a throw's `preview`, the sliders'
  `ranges`, the reads; a Pause (not a Resume) is every page's too. A Release is not (host/safety/powerrules.py);
- refusals repeat a sim command's `action` (the page routes the answer by it).

`admit_common` is the check order the served machine makes before its own (host/served/realcmd.py: its device, the emulator's pause).
A refusal is `verbs.refusal`."""

from __future__ import annotations

from collections.abc import Callable

from hwc.serve.policy import Policy

from host.session import leasing
from host.contract.verbtable import VERBS as verbs

# The machine's (host/served/reallive.py), derived from the verb table (host/contract/verbtable.py): Stop and a script's Stop are every page's;
# `claim` takes or renews the lease (host/served/realcmd.py). emu and real share it.
REAL_POLICY = verbs.policy_for("real")
DRIVES = REAL_POLICY.drives
refusal = verbs.refusal  # the one refusal shape (hwc/serve/verbtable.py), re-exported for the machines' callers
KINDS = (
    verbs.message_types()
)  # every type of every kind: one not on this kind is refused by verbs.allowed, naming where it is
CERTIFY_S = 120.0  # s one certification call's worker may say nothing before it is called stuck (its walk tells its progress: worker.CallFuture.answer; its trajectory's check, its way home: host/served/realscripts.py, each)
ACTED = "acted"  # admit's verdict for a Pause or Resume: done here, nothing queued

Device = Callable[[object, dict, object], "str | None"]  # (live, msg, its row) -> why it is refused here, or None


def admit_common(live, msg, page, kind: str, policy: Policy, device: Device | None = None):
    """The checks both machines make before their own, in one order: a JSON object with a string type (and action); a type of KINDS;
    the verb on this kind, and not a person's alone (`gui_only`); its bounds (verbs.check); `device` (the real machine: an absent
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
    if why := (
        verbs.allowed(v, kind)
        or leasing.gui_refusal(live, msg, page)
        or (k == "claim" and v is None and f"claim: no action {act!r} (none, or take)")
    ):
        return _no(live, msg, page, kind, why)
    try:
        verbs.check(v, msg)
    except ValueError as e:
        return _no(live, msg, page, kind, str(e))
    if device is not None and (why := device(live, msg, v)):
        return _no(live, msg, page, kind, why)
    return _admit_driver(live, msg, page, kind, policy)


def _admit_driver(live, msg, page, kind: str, policy: Policy):
    """The end of admit_common, about who may drive: the bench's hold (`hold` takes it; a live one refuses others), then the lease."""
    k = msg["type"]
    if k == "hold":  # moves nothing either: whose the bench is (host/session/leasing.py)
        return _no(live, msg, page, kind, why) if (why := leasing.admit_hold(live, msg, page)) else "claimed"
    if why := leasing.held_refusal(live, msg, leasing.names_hold(live, page), policy):
        return _no(live, msg, page, kind, why)
    if (
        k == "claim"
    ):  # before the pause: a claim moves nothing; the hub gives the page the lease (host/session/leasing.py)
        return leasing.admit_claim(live, msg, page)
    if not leasing.leads(live, msg, page, policy):
        return _no(live, msg, page, kind, leasing.not_leading(live, msg))
    if policy.key(msg) not in policy.free:
        leasing.person_drives(live, page)
    return None


def _no(live, msg, page, kind: str, why: str) -> bool:
    """A refusal, said to its page (verbs.refusal: the one shape); False."""
    live._out(verbs.refusal(msg, why, page, kind))
    return False
