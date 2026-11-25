"""The real machine's commands (host/reallive.py): what a page may send, who may, and what each does.

Everyone watches; the lease (hwc.serve.lease) says who commands. Stop is every page's. Anything else that drives the machine (a power
action but stop, a mode, later a script or a record) is taken only from the page that holds the lease, and a page holds it after a
`claim` (taken, a no-op: the lease is renewed by any command the session takes, so a script client sends one a second to keep it
past hwc.serve.lease.LEASE). A page that has not claimed is refused with the way out in the message.

`run` executes on the command thread (the machine answers a power action within REPLY_TIMEOUT: never on the server's loop); the
actions are host/realsession.Session's own (its release guard, its enable rule), nothing new."""

from __future__ import annotations

from hwc.serve.inbox import refusal

from .policy import KINDS, REAL_POLICY

ACTIONS = ("enable", "release", "stop", "clear", "reboot")


def admit(live, msg, page) -> bool | str:
    """True: queue it; False: refused here (said to its page); "claimed": acted on at once (a claim)."""
    kind = msg.get("type") if isinstance(msg, dict) else None
    act = msg.get("action") if isinstance(msg, dict) else None
    if not isinstance(kind, str) or not isinstance(act, (str, type(None))):
        return _no(live, page, msg, "a command is a JSON object with a string type (and action)")
    if kind not in KINDS:
        return _no(live, page, msg, f"unknown command {kind!r}")
    if kind == "claim":
        return "claimed"
    if REAL_POLICY.key(msg) not in REAL_POLICY.free and live.lease.holder != page:
        return _no(live, page, msg, f"{kind}: this page is read-only until it claims the machine ({{type: claim}})")
    return True


def refused(msg, why: str, page) -> dict:
    """A refused command's answer to its page (re its type: the page routes by it)."""
    return refusal(msg, why, page, REAL_POLICY)


def _no(live, page, msg, why: str) -> bool:
    live._out(refused(msg, why, page))
    return False


def run(live, page, msg: dict) -> None:
    """One admitted command, on the command thread; ValueError / LinkError: refused, nothing changed."""
    kind, s = msg["type"], live.session
    if kind == "power":
        action = msg.get("action")
        if action not in ACTIONS:
            raise ValueError(f"power: {action!r}: one of {ACTIONS}")
        s.power(action, force=msg.get("force") is True, leg=msg.get("leg"))
        if action != "enable":
            live.started_by = None  # whatever drove it is over (the host holds where the encoders say)
    elif kind == "mode":
        if msg.get("mode") != "idle":
            raise ValueError(f"mode {msg.get('mode')!r}: the real machine holds (idle) for now")
        s.set_mode("hold")
        live.started_by = None
    else:
        raise ValueError(f"{kind}: not on the real machine yet")
