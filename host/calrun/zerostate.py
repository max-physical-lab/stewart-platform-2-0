"""The injected doubt of the zeros (calrun.zeros.inject, `cal zeros-inject`; the emulator's launch flag --zeros-doubted is the same call): an overlay in
memory that refuses exactly as a real doubt and shows as injected, but writes no store and is gone on a restart. Only calrun.zeros.clear lifts it.
A real zero is trusted by the camera's own commit (host/calrun/rezero.py camera), never by this module."""

from __future__ import annotations

from host.machine.machine import zeros_refusal
from host.rules import zeros


def seed_doubted(s, detail: str | None):
    """The launch flag (--zeros-doubted, the eval hook; the emulated machine only): the same injection as calrun.zeros.inject, at the hub's start,
    so a restart seeds it again. Returns the session for the caller."""
    if detail is not None:
        inject(s, detail)
    return s


def inject(s, detail: str = "", legs: tuple[int, ...] = ()) -> dict:
    """calrun.zeros.inject: the machine's zeros doubted by injection. The refusal is the real doubt's text with reason `injected` (and `: detail`
    when given), so Enable and the drives refuse it as they would a real doubt. Only the machine's overlay is set: the store and the real flag are
    not written, so no check or restart writes trusted. Returns what Enable says now."""
    m = s.machine
    named = legs or tuple(range(6))
    reason = zeros.INJECTED if not detail else f"{zeros.INJECTED}: {detail}"
    # an injected doubt ends the turns-proven state first; lifting it (clear) restores no proof (host/rules/zeros.py)
    zeros.end_turns_proven(m)
    m.zeros_injected = zeros.Zeros(zeros.DOUBTED, reason=reason, legs=named, kind=zeros.INJECTED).refusal()
    return {"ok": True, "msg": m.zeros_injected, "legs": list(named)}


def clear(s) -> dict:
    """calrun.zeros.clear: lifts an injected doubt and nothing else. With no injection it does nothing. A real doubt still refuses after it: the
    clear removes the overlay and never writes trusted; what is left is the real state."""
    m = s.machine
    if m.zeros_injected is None:
        return {
            "ok": False,
            "msg": "no injected doubt to clear",
            "refusal": zeros_refusal(m.zeros_unverified, m.zeros_injected),
        }
    m.zeros_injected = None
    return {"ok": True, "msg": "injected doubt cleared", "refusal": zeros_refusal(m.zeros_unverified, m.zeros_injected)}
