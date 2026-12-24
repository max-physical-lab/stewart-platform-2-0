"""Which whole turn an ambiguous leg is on: the host's one decision for a leg the G474 refused (firmware/g474/core/fw_turn.c). Pure: the caller
reads the camera (host/served/realturn.py) and the G474's structured ambiguity (HEALTH, wire rev 3); this module decides, with the one whole-turn rule
(host/safety/continuity.py `whole_turn`, shared with the continuity check and the operator's re-zero).

A leg's crank is its encoder residue (mod one motor turn, TURN = 22.5 crank deg) plus a whole number of turns. The encoder gives the residue; the
whole turn needs an absolute source. The G474 refuses a leg whose residue is more than a quarter turn (AMBIGUOUS, host/safety/continuity.py) from
its reference, so a plate that moved further than that during a power gap cannot be relabelled by the G474 alone. The host supplies the
reference: the camera's crank for that leg (kin/crank.py, the one IK). The camera is the absolute authority: its nearest whole turn to the
residue is the leg's turn, whatever the encoder reads now. The fraction stays the encoder's (the residue).

The sources:
    camera   the absolute one: which whole turn (the plate's pose through the one IK). Used whenever it has a fresh pose.
    encoder  the residue (the G474's Δ, to 0.1°): the fraction the pick keeps.
    last pose the G474's refusal is measured from the same pose (the file holds what the reads said before the gap), so it is the basis of the
             residue (the reference Δ is measured from), never a candidate for the whole turn. Its age does not enter: a stale file cannot bound the turn.
             With no such pose the residue is not known: the camera's crank itself is named, and the G474 takes the turn nearest it, or refuses the
             leg again with a Δ from that crank, which gives the residue.
    IMU      none: it only detects (host/calrun/tiltwatch.py). Gravity carries tilt only (#340), so it cannot tell whole turns apart; with no camera
             pose a leg is refused and waits for the board (#909, #938).
    turns    the calibration's window is the G474's own prior: the refusal says it was wrong for that leg. Not a source.

Derived margins (every number is measured or a firmware constant):
    AMBIGUOUS        0.25 turn (5.6°): the G474's own window: a leg it refuses is more than this from its reference
    RETRY_S          2 · FW_MISSES · FW_NO_REPLY ≈ 0.9 s: a leg's origin is settled within FW_MISSES no-reply periods; one retry per leg
                     per such period, so a refused leg is not asked again sooner than the G474 can answer.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from host.link.calmodel import TURN
from host.base.fwcfg import const
from host.base.linkvocab import QREF_MAX
from host.safety.continuity import whole_turn

RETRY_S = (
    2 * const("MISSES") * const("NO_REPLY")
)  # link s between two attempts on one leg (a refused origin is not asked again sooner)


@dataclass(frozen=True)
class Pick:
    """One leg's decision: `q_ref` (G474 frame, rad) the CONFIG names for it when accepted, else None with `why` (said once per reason)."""

    leg: int
    q_ref: float | None
    why: str = ""

    @property
    def accepted(self) -> bool:
        return self.q_ref is not None


def pick(leg: int, reference: float | None, delta: float | None, camera: float | None) -> Pick:
    """The q_ref for `leg`, or a refusal. All angles in the G474 frame (crank rad, the encoder's, whole turns included).

    reference: the angle the G474's refusal was measured from (the host's last CONFIG q_ref for the leg, else its pre-silence angle from the
               last-pose file); None when the host has neither: the camera's crank is named as it is.
    delta:     the G474's Δ for the leg (its fresh HEALTH tail's ambiguity, realturn.named_legs), rad; None when no fresh HEALTH gives it (not named, or stale).
    camera:    the camera's crank for the leg (the one IK of the camera's pose, minus the zero error), rad; None when no fresh trusted pose.
    """
    if delta is None:
        return Pick(
            leg,
            None,
            f"leg {leg}: not named ambiguous by a fresh G474 HEALTH (none since open, or a stale one gives no Δ): its residue is not known, not guessed",
        )
    if camera is None:
        return Pick(leg, None, f"leg {leg}: no fresh trusted camera pose")
    q_ref = camera
    if reference is not None:
        residue = (
            reference + delta
        )  # the encoder's residue, placed at its nearest whole turn to the reference (the G474's own candidate)
        k, _ = whole_turn(
            residue, camera, TURN
        )  # the camera's nearest whole turn to the residue (host/safety/continuity.py)
        q_ref = residue + k * TURN
    if abs(q_ref) > QREF_MAX:
        return Pick(leg, None, f"leg {leg}: camera crank {math.degrees(q_ref):.1f}° is beyond what a CONFIG can name")
    return Pick(leg, q_ref)
