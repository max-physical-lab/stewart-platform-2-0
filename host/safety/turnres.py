"""Which whole turn an ambiguous leg is on: the host's one decision for a leg the G474 refused (firmware/g474/core/fw_turn.c). Pure: the caller
reads the camera (host/served/realturn.py) and the G474's structured ambiguity (HEALTH, wire rev 3); this module decides, with the one whole-turn rule
(host/safety/continuity.py `whole_turn`, shared with the continuity check and the operator's re-zero).

A leg's crank is its encoder residue (mod one motor turn, TURN = 22.5 crank deg) plus a whole number of turns. The encoder gives the residue; the
whole turn needs an absolute source. The G474 refuses a leg whose residue is more than a quarter turn (AMBIGUOUS, host/safety/continuity.py) from
its reference, so a plate that moved further than that during a power gap cannot be relabelled by the G474 alone. The host supplies the
reference: the camera's crank for that leg (kin/crank.py, the one IK), accepted only when it agrees with the encoder's residue, placed at its
nearest whole turn, within AGREE. With AGREE a fraction of a turn, the nearest whole turn of the residue to the camera is the true one: a
wrong turn needs the camera to be off by half a turn (11.25°), which AGREE refuses.

The sources:
    camera   the absolute one: which whole turn (the plate's pose through the one IK). Used whenever it has a fresh pose.
    encoder  the residue (the G474's Δ, to 0.1°): the second, independent measurement the camera is checked against. Used.
    last pose the G474's refusal is measured from the same pose (the file holds what the reads said before the gap), so a file that agrees
             with the residue within a quarter turn could never have been refused, and one that does not is stale. It is the basis of the residue
             (the reference Δ is measured from), never a candidate for the whole turn. Its age does not enter: a stale file cannot bound the turn.
    IMU      without a camera pose only (#907, `pick_gravity`): gravity carries tilt only (#340), so it chooses every ambiguous leg's turn at once and
             only when one choice fits alone (host/calrun/imuturn.py `choose`: its OK_DEG and APART_DEG). Two legs a turn off the same way can lean
             the plate by about a degree, which it refuses. A turn it did choose is proven by the zero check, whose probes move the legs, before Enable.
    turns    the calibration's window is the G474's own prior: the refusal says it was wrong for that leg. Not a source.

Derived margins (every number is measured or a firmware constant):
    SIGMA_STILL_DEG  0.16°  one still's per-leg crank sd (host/cal/camnoise.py, the upper end of the 38-still baseline)
    DELTA_ERR_DEG    0.05°  the G474 sends Δ in tenths of a degree (fw_turn.c tenth_deg, the HEALTH tail): rounding uniform ±0.05°, sd 0.05/√3
    AGREE_SD_DEG     √(2σ² + (δ/√3)²) ≈ 0.228°: the sd of the difference of the camera's crank and the residue (a camera value and a reference, each
                     with a still's sd, plus the rounding: the binder is the camera's still sd)
    AGREE_DEG        4 · AGREE_SD_DEG ≈ 0.91°: the gate. A normal error past 4 sd is ~6e-5 of the time; the tests pin the boundary.
    AMBIGUOUS        0.25 turn (5.6°): the G474's own window. AGREE is a sixth of it, so an accepted reference is always one the G474 takes.
    RETRY_S          2 · FW_MISSES · FW_NO_REPLY ≈ 0.9 s: a leg's origin is settled within FW_MISSES no-reply periods; one retry per leg
                     per such period, so a refused leg is not asked again sooner than the G474 can answer.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from host.cal.camnoise import SIGMA_STILL_DEG
from host.link.calmodel import TURN
from host.link.fwcfg import const
from host.link.wiremsg import QREF_MAX
from host.safety.continuity import whole_turn

DELTA_ERR_DEG = 0.05  # deg: half a tenth, the G474's Δ resolution (fw_turn.c tenth_deg, lround(deg * 10))
AGREE_SD_DEG = math.sqrt(2 * SIGMA_STILL_DEG**2 + (DELTA_ERR_DEG / math.sqrt(3)) ** 2)  # deg: sd of the camera-vs-residue difference
AGREE_DEG = 4 * AGREE_SD_DEG  # deg: the gate (four sd); the largest camera-vs-residue gap accepted
AGREE = math.radians(AGREE_DEG)  # rad: the camera's crank and the residue's nearest whole turn agree within this, or the leg is refused
AGREE_SD = math.radians(AGREE_SD_DEG)  # rad: the unit of a Pick's confidence `z`
RETRY_S = 2 * const("MISSES") * const("NO_REPLY")  # link s between two attempts on one leg (a refused origin is not asked again sooner)


@dataclass(frozen=True)
class Pick:
    """One leg's decision: `q_ref` (G474 frame, rad) the CONFIG names for it when accepted, else None with `why` (said once per reason). `z`: the
    confidence, the camera's agreement with the residue's turn in sd of their difference (nan where no agreement was measured). `slip`: camera −
    encoder (rad) past AGREE; q_ref is then the encoder's own turn nearest the camera, so the leg reads, but its angle is not trusted (the
    gear slipped, or the camera is wrong: realturn holds the leg unconfirmed until a re-zero from the camera)."""

    leg: int
    q_ref: float | None
    why: str = ""
    z: float = math.nan
    slip: float | None = None
    by: str = "camera"  # which source chose it: "camera", or "imu" (the zero check then has to pass before Enable)

    @property
    def accepted(self) -> bool:
        return self.q_ref is not None


def pick_gravity(leg: int, chosen: float | str) -> Pick:
    """The q_ref for `leg` with no camera pose: the angle (G474 frame, rad) the plate IMU chose for it among every ambiguous leg's turns at once
    (realturn: imuturn.choose), or why it chose none."""
    if isinstance(chosen, str):
        return Pick(leg, None, f"leg {leg}: no fresh trusted camera pose, and the plate IMU chooses no whole turn: {chosen}", by="imu")
    if abs(chosen) > QREF_MAX:
        return Pick(leg, None, f"leg {leg}: the IMU's crank {math.degrees(chosen):.1f}° is beyond what a CONFIG can name", by="imu")
    return Pick(leg, chosen, by="imu")


def pick(leg: int, reference: float | None, delta: float | None, camera: float | None, rezeroing: bool = False) -> Pick:
    """The q_ref for `leg`, or a refusal. All angles in the G474 frame (crank rad, the encoder's, whole turns included).

    reference: the angle the G474's refusal was measured from (the host's last CONFIG q_ref for the leg, else its pre-silence angle from the
               last-pose file); None when the host has neither.
    delta:     the G474's Δ for the leg (its HEALTH tail's ambiguity, realturn.named_legs), rad; None when the G474 does not name the leg.
    camera:    the camera's crank for the leg (the one IK of the camera's pose, minus the zero error), rad; None when no fresh trusted pose.
    rezeroing: a camera re-zero is under way (host/camera/visionzero.py): a leg the camera disagrees with is read on the encoder's own turn
               nearest the camera (Pick.slip), since the re-zero replaces its zero anyway. Never otherwise: a turn is not guessed.
    """
    if delta is None:
        return Pick(leg, None, f"leg {leg}: not named ambiguous by the G474 (its HEALTH tail): its residue is not known, not guessed")
    if reference is None:
        return Pick(leg, None, f"leg {leg}: no reference angle (no last pose, no CONFIG q_ref sent)")
    if camera is None:
        return Pick(leg, None, f"leg {leg}: no fresh trusted camera pose")
    residue = reference + delta  # the encoder's residue, placed at its nearest whole turn to the reference (the G474's own candidate)
    k, gap = whole_turn(residue, camera, TURN)  # the camera's distance to the residue's nearest whole turn (host/safety/continuity.py)
    z = abs(gap) / AGREE_SD
    off = abs(gap) > AGREE
    why = f"leg {leg}: camera and encoder disagree by {math.degrees(gap):+.2f}° (> {AGREE_DEG:.2f}°)" if off else ""
    if off and not rezeroing:
        return Pick(leg, None, f"{why}: not relabelled (cal vision-apply re-zeros from the camera: after a gear slip)", z)
    q_ref = residue + k * TURN if off else camera
    if abs(q_ref) > QREF_MAX:
        return Pick(leg, None, f"leg {leg}: camera crank {math.degrees(q_ref):.1f}° is beyond what a CONFIG can name", z)
    return Pick(leg, q_ref, why, z, gap if off else None)
