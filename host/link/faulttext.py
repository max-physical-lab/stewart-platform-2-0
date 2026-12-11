"""The G474's fault text, read for the one thing the host acts on: which legs it refused as ambiguous, and by how much (firmware/g474/core/fw_turn.c,
the origin's refusal: `leg N ambiguous: Δ±d.d deg from the last angle ...`).

The text is the only channel that says it (STATUS carries qok, not why a leg has no angle), and it is lossy: the fault holds FW_FAULT_LEN (192)
bytes and each message is about 120, so a third ambiguous leg is not named at all (fw_text.c fw_say appends what fits). A leg named here is
ambiguous; a leg not named is not known to be, and the host does not guess (host/served/realturn.py refuses it, saying so).

Δ is the offset of the residue's nearest whole turn from the reference the G474 used: residue ≡ reference + Δ (mod one turn). The G474 prints
it to 0.1° (fw_turn.c tenth_deg), so each Δ is good to ±DELTA_ERR_DEG; the reference is the host's CONFIG q_ref if one was sent, else the
G474's own pre-silence angle (host/safety/turnres.py)."""

from __future__ import annotations

import math
import re

DELTA_ERR_DEG = 0.05  # half a tenth of a degree: the G474 prints Δ with one decimal (fw_turn.c tenth_deg, lround(deg * 10))
_MESSAGE = re.compile(r"leg (\d) ambiguous: Δ([+-]\d+\.\d) deg")  # the firmware's text, as the host reads it (UTF-8 Δ)


def ambiguous_offsets(fault: str | None) -> dict[int, float]:
    """leg -> Δ (rad), for every leg the fault text names as ambiguous. A leg named twice (its origin refused again, after a q_ref) keeps the
    last message: the fault text grows in the order the G474 said things, so the last is the newest."""
    out: dict[int, float] = {}
    for m in _MESSAGE.finditer(fault or ""):
        out[int(m.group(1))] = math.radians(float(m.group(2)))
    return out
