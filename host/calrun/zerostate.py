"""The vision calibration's own proof of its zeros (the calibration rewrite, phase 2): a successful vision calibration near home, on the board
or the stickers (#1208: off home it decides whole turns only), writes the trusted zeros state (vision, rev). Its camera fit is the verification,
so no separate still is taken after it; the operator's zero check (zerocheck.run) stays for a check the operator asks for. The write is one store write under the actor `host:zeros`, whose one key is `zeros`.

The injected doubt (calrun.zeros.inject, `cal zeros-inject`; the emulator's launch flag --zeros-doubted is the same call) is an overlay in memory:
it refuses exactly as a real doubt and shows as injected, but writes no store and is gone on a restart. Only calrun.zeros.clear lifts it."""

from __future__ import annotations

from host.cal.calstore import Conflict, origin_of
from host.calrun import calreads, imucross
from host.calrun.zerocheck import adopt_rev
from host.machine.machine import zeros_refusal
from host.rules import zeros

ACTOR = "host:zeros"
REASON = "zeros verified by the vision calibration near home"  # (the board or the stickers: host/camera/visionzero.py, #1208)


def trust_by_vision(vc) -> dict:
    """The board calibration's zeros trusted, on the vision thread, after its calibrate job wrote them. A refusal, or a change by another writer
    since, is said and nothing is written. Never raises."""
    s = vc.live.session
    store = calreads.store(s)
    before = s.machine.zeros_unverified
    xc = imucross.check(
        s
    )  # (#1030: the plate IMU at rest must agree with the FK at home, or the camera's zeros stay doubted)
    if xc.state == imucross.REFUSE:
        return {"ok": False, "msg": f"zeros not trusted: {xc.msg}"}
    try:
        doc = store.update(ACTOR, REASON, _trust, origin=origin_of("vision", verb="calrun.vision.apply"))
    except Conflict as err:
        return {"ok": False, "msg": f"zeros not trusted: {err}"}
    adopt_rev(s, doc)
    if not vc.slip.clear_if(s.machine, before):  # the slip guard refused the zeros while this ran: its refusal stands
        return {"ok": False, "rev": doc["rev"], "msg": f"refused while this ran: {s.machine.zeros_unverified}"}
    return {"ok": True, "rev": doc["rev"], "msg": f"{REASON}; {xc.msg}"}


def _trust(doc: dict) -> None:
    doc["zeros"] = zeros.Zeros(zeros.TRUSTED, source=zeros.VISION, rev=int(doc.get("rev", 0)) + 1).to_doc()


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
