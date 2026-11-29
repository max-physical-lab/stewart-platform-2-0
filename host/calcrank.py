"""The crank-level rig's calibration writes (calrun.trim, calrun.current, calrun.zero.apply with source manual or skip): through the rig's lock,
on its engine. Moved out of host/calverbs.py (06 P3.7: that file is at its size limit). The skip source is host/skipapply.py's, behind its own
checks; `manual` is the page's measured truth, `landing` the reads confirmed by the operator (calverbs.zero_apply)."""

from __future__ import annotations

from host import calverbs
from host.rigverbs import legs_of


def write(live, action: str, msg: dict):
    if live.crank is None:
        raise ValueError(f"calrun.{action}: this machine is not a crank-level rig")
    eng = live.crank
    with live.crank.lock:
        if action == "trim":
            return calverbs.trim(eng, int(msg["leg"]), float(msg["deg"]))
        if action == "current":
            return calverbs.current(eng, [float(x) for x in (msg["ma"] if isinstance(msg["ma"], list) else [msg["ma"]] * 6)])
        if msg.get("source") == "skip":
            from host import skipapply  # noqa: PLC0415 (06 P3.7: the skip's zero, from the monitor's pending decision)

            return skipapply.apply(live, eng, msg)
        if msg.get("source") not in ("manual", "landing"):
            raise ValueError(f"zero.apply: source {msg.get('source')!r}: manual, landing or skip")
        rev = msg.get("expect_rev")
        return calverbs.zero_apply(eng, legs_of(msg["legs"]), msg.get("truth_deg"), None if rev is None else int(rev),
                                   msg.get("keep_fraction") is True, source=msg["source"])
