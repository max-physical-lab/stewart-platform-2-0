"""The one-shot migration of the legacy `zeros` marker to the zeros state (the calibration rewrite, phase 2).

Every hub start runs `calcli migrate-zeros` (deploy/hooks/launch.sh). It is idempotent: a block that already names a state is left alone, and after it the readers know only
the state block (host/rules/zeros.py). `decide` is the whole rule: trusted(vision, rev) only when a camera still verified the marker (the marker
says checked and safe, and the history row of that still says so) and no zero-changing write came after that still. Every other case is
doubted (MIGRATED_UNVERIFIED); a file with no zeros block is doubted as never written. Nothing here trusts an IMU or a manual write."""

from __future__ import annotations

from host.cal.calhist import Entry
from host.cal.calstore import CalStore, origin_of
from host.rules import zeros

ACTOR = "cal:migrate"  # host/cal/calrules.py: its one key, `zeros`
VERIFIED = "verified by a still"  # the zero check's reason for a still that passed the accuracy bound (host/calrun/zerocheck.py _mark)
# The writes that change the zeros or start such a change: any of them after the verifying still leaves the zeros doubted.
ZERO_CHANGING = frozenset({"zero", "turns", "trim_pending", "pending"})


def _verifying(rows: list[Entry]) -> Entry | None:
    """The last history row of a zero check that passed (the zeros marker written by the camera still), or None."""
    found = None
    for r in rows:
        if r.actor == "host:zerocheck" and "zeros" in r.keys and VERIFIED in r.reason:
            found = r
    return found


def decide(rows: list[Entry], legacy: object) -> zeros.Zeros:
    """The zeros state for a legacy marker (`legacy`, the file's `zeros` block or None) and the calibration history rows."""
    if not isinstance(legacy, dict):
        return zeros.Zeros(zeros.DOUBTED, reason=zeros.NO_ZEROS)
    pose = legacy.get("pose_deg")
    doubted = zeros.Zeros(
        zeros.DOUBTED,
        reason=zeros.MIGRATED_UNVERIFIED,
        legs=tuple(int(i) for i in legacy.get("legs") or ()),
        rev=legacy.get("rev"),
        pose_deg=None if pose is None else tuple(float(x) for x in pose),
    )
    if not (legacy.get("checked") and legacy.get("safe")):
        return doubted
    verifying = _verifying(rows)
    if verifying is None:
        return doubted
    if any(ZERO_CHANGING & set(r.keys) for r in rows if r.rev > verifying.rev):
        return doubted
    return zeros.Zeros(zeros.TRUSTED, source=zeros.VISION, rev=verifying.rev)


def block_for(doc: dict, rows: list[Entry]) -> dict | None:
    """The zeros block the migration writes for this store document, or None when it already names a state (the second run changes nothing)."""
    z = doc.get("zeros")
    if isinstance(z, dict) and "state" in z:
        return None
    return decide(rows, z).to_doc()


def migrate(store: CalStore) -> dict:
    """Rewrites the legacy marker as one store write, guarded by the rev it was read at. Returns {"changed", "rev", "state"}."""
    doc = store.read()
    block = block_for(doc, store.history())
    if block is None:
        return {"changed": False, "rev": doc.get("rev"), "state": doc["zeros"]["state"]}

    def fn(d: dict) -> None:
        d["zeros"] = block

    out = store.update(
        ACTOR, "migrate the legacy zeros marker to the zeros state", fn, expect_rev=doc.get("rev"), origin=origin_of("migrate", verb="cal.migrate-zeros")
    )
    return {"changed": True, "rev": out.get("rev"), "state": block["state"]}
