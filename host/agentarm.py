"""agentArm (13 §A5, U12): no agent drives the real machine unless the user, at the playground, armed it for a while.

On kind=real (and on an emulated hub built with `make_app(machine=emu, agent_arm=True)`, the tests'), a lease verb whose row says
`agent_arm` (host/verbtable.py: enable, release, clear, reboot, mode, move, script, claim, …) from an "agent" connection
(host/leasing.py role: anything but `?role=gui` with this server's own Origin) is refused with code `agent_not_armed` unless the
hub is armed: `agent.arm {minutes 1..30}`, a GUI connection's only (gui_only), sets `until`. Stop, a script's Stop and every read
are never gated (their rows say no `agent_arm`); a GUI connection never is. The simulation has no gate. Arming and expiry go in
the session's event log; frames and hello carry `agentArm`: null (no gate on this hub) or {until (epoch s | null), by, left (s)}.
The threat model is misuse and unconsented automation, not a program forging a browser (that breaks the project's rules, and the
log keeps every connection's role)."""

from __future__ import annotations

import time
import weakref

from . import leasing, verbs

MINUTES = (1, 30)
_STATE: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # live -> {"until", "by", "logged"}


def gate(live, on: bool) -> None:
    """Whether this hub's agents need arming (kind=real always; an emulated hub only when built so: host/server.py)."""
    if on:
        _STATE[live] = {"until": None, "by": None, "logged": True}
    else:
        _STATE.pop(live, None)


def _log(live, kind: str, **kw) -> None:
    log = getattr(getattr(live, "session", None), "log", None)
    if log is not None:
        log.add("agentArm", event=kind, **kw)


def _left(live, now: float | None = None) -> float:
    """s the arm has left (0: not armed); an expiry is logged once."""
    s = _STATE.get(live)
    if s is None or s["until"] is None:
        return 0.0
    left = s["until"] - (time.time() if now is None else now)
    if left <= 0 and not s["logged"]:
        s["logged"] = True
        _log(live, "expired", by=s["by"])
    return max(0.0, left)


def arm(live, msg: dict, page) -> str:
    """`agent.arm` (a GUI's; admit has checked the role): armed for `minutes` from now. ValueError: out of range, or no gate here."""
    s = _STATE.get(live)
    if s is None:
        raise ValueError("agent.arm: this hub has no agent gate (the simulation, or an emulator built without one)")
    m = msg.get("minutes")
    if isinstance(m, bool) or not isinstance(m, int) or not MINUTES[0] <= m <= MINUTES[1]:
        raise ValueError(f"agent.arm: minutes {m!r}: an integer {MINUTES[0]}..{MINUTES[1]}")
    s.update(until=time.time() + 60 * m, by=leasing.who(live, page) or f"page #{page}", logged=False)
    _log(live, "armed", minutes=m, by=s["by"], page=page)
    return "acted"


def check(live, msg: dict, page) -> str | None:
    """Why this command may not run (`agent_not_armed: …`), or None: no gate, a verb that needs none, a GUI, or armed."""
    if live not in _STATE or leasing.role(live, page) == "gui":
        return None
    v = verbs.find(msg)
    if v is None or not v.agent_arm or _left(live) > 0:
        return None
    return ("agent_not_armed: an agent may drive this machine only while the user has armed it: ask the user to arm agents "
            "from the playground (the DRIVER chip's Arm)")


def frame(live) -> dict | None:
    """hello/frame `agentArm`: null (no gate on this hub), else {until, by, left}."""
    s = _STATE.get(live)
    if s is None:
        return None
    left = _left(live)
    return {"until": s["until"] if left > 0 else None, "by": s["by"] if left > 0 else None, "left": round(left, 1)}
