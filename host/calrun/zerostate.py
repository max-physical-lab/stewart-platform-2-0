"""The board calibration's own proof of its zeros (the calibration rewrite, phase 2): a successful board vision calibration writes the trusted zeros
state (vision, rev). Its camera fit is the verification, so no separate still is taken after it; the operator's zero check (zerocheck.run) stays
for a check the operator asks for. The write is one store write under the actor `host:zeros`, whose one key is `zeros`."""

from __future__ import annotations

from host.cal.calstore import Conflict, origin_of
from host.calrun import calreads
from host.calrun.zerocheck import adopt_rev
from host.rules import zeros

ACTOR = "host:zeros"
REASON = "zeros verified by the board vision calibration"


def trust_by_board(vc) -> dict:
    """The board calibration's zeros trusted, on the vision thread, after its calibrate job wrote them. A refusal, or a change by another writer
    since, is said and nothing is written. Never raises."""
    s = vc.live.session
    store = calreads.store(s)
    before = s.machine.zeros_unverified
    try:
        doc = store.update(ACTOR, REASON, _trust, origin=origin_of("vision", verb="calrun.vision.apply"))
    except Conflict as err:
        return {"ok": False, "msg": f"zeros not trusted: {err}"}
    adopt_rev(s, doc)
    if not vc.slip.clear_if(s.machine, before):  # the slip guard refused the zeros while this ran: its refusal stands
        return {"ok": False, "rev": doc["rev"], "msg": f"refused while this ran: {s.machine.zeros_unverified}"}
    return {"ok": True, "rev": doc["rev"], "msg": REASON}


def _trust(doc: dict) -> None:
    doc["zeros"] = zeros.Zeros(zeros.TRUSTED, source=zeros.VISION, rev=int(doc.get("rev", 0)) + 1).to_doc()


def seed_doubted(s, reason: str | None):
    """The eval hook (host/server.py --zeros-doubted; the emulated machine only): the machine's zeros doubted at its launch, refused with the text
    a failed re-zero shows (zeros.REFUSAL). In memory only: the calibration file is left as it is (a zeros block written alone would not read as
    the calibration), and the launch flag seeds it again on every start, so a restart does not clear it. Returns the session for the caller."""
    if reason is not None:
        s.machine.zeros_unverified = zeros.Zeros(zeros.DOUBTED, reason=reason).refusal()
    return s
