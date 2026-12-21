"""The machine's zeros: one state for the whole machine, read by the motion gate and by status (the calibration rewrite, phases 1–2).

`trusted(source, rev)`: a camera still verified the zeros the board vision calibration wrote, at the store rev of that verification.
`doubted(reason, legs)`: the zeros may be wrong, or were never verified. The state is the machine's, not a leg's, because the one remedy
recalibrates every leg. Doubted refuses MOTION and names that remedy; Enable is never refused for the zeros (#1559). A zero with no writer
is not a zero: a trusted state always names its source and rev. A store block with no state is doubted, never trusted: there is no legacy
reader: the one-shot migration of the old marker is retired (#1038, every store a hub opens names a state)."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable

from core.paths import hardware_json

TRUSTED = "trusted"
DOUBTED = "doubted"

VISION = "vision"  # the camera still that verifies the board calibration's zeros (the only writer of a trusted state)
SOURCES = (VISION,)

NO_ZEROS = "no zeros written yet: no vision calibration has run"
STATE_MISSING = "the zeros block has no state: the store predates the zeros state (run a vision calibration)"
# The kinds of doubt, and the one table of what each names as its remedy: the words the refusal and readiness show, and the host.client command
# that resolves it. A real doubt is lifted by a camera still or the board's vision calibration; an injected one (a live test's, calrun.zeros.inject)
# by calrun.zeros.clear alone. No other module owns these texts.
DOUBT = "doubt"
INJECTED = "injected"
REMEDIES: dict[str, tuple[str, str]] = {
    DOUBT: (
        "a camera still of the board or the plate's stickers at rest, off or stopped (never while on): near home it writes the zeros from the "
        "camera and trusts them; away from home it writes/proves the whole turns only and the fraction waits for a still near home",
        "uv run python -m host.client cal vision-check",
    ),
    INJECTED: (
        "run `cal zeros-clear` (calrun.zeros.clear): this doubt is injected, and only that clears it",
        "uv run python -m host.client cal zeros-clear",
    ),
}
# The text motion and status show for a doubted zero (the agentbench grader imports it): {reason} is the doubt's reason, {remedy} its kind's remedy.
REFUSAL = "motion refused: zeros doubted ({reason}): {remedy}"  # (Enable is never refused for the zeros, #1559)

# Turns proven (phase 2, #1030, #1191): a camera still at rest saw every leg less than a half turn off, so no whole turn is in doubt; the encoder's
# fraction is not proven. While that holds the zeros stay doubted, and only these two actions pass: Enable, and a slow `move home` (its speed cap is
# host/cal/zerogate.py). Every other action is refused, and the refusal names this state and the one step that ends it.
PROVEN_ACTIONS = ("enable", "move_home")


def proven_permits(action: str) -> bool:
    """Whether the turns-proven state lets `action` through (the allow-list: nothing else passes)."""
    return action in PROVEN_ACTIONS


def proven_refusal(action: str) -> str:
    """What an action the turns-proven state refuses says: the state, the allowed actions, and the step that ends it (an agent can act on it)."""
    allowed = " and ".join(PROVEN_ACTIONS)
    return (
        f"{action} refused: the whole turns are proven at rest but the zeros are still doubted (the fraction is unproven); "
        f"the only actions allowed are {allowed} (move home at most at the speed cap); a camera still near home then writes and trusts the zeros "
        "(away from home it only writes/proves the whole turns again)"
    )


@dataclass(frozen=True)
class Zeros:
    state: str
    source: str | None = None  # trusted: the writer (SOURCES)
    rev: int | None = (
        None  # trusted: the store rev of the verifying write; doubted: the zero marker's rev (may be None)
    )
    reason: str = ""  # doubted: why, as the detector said it
    legs: tuple[int, ...] = ()  # doubted: the legs the detector named (the remedy does not depend on them)
    pose_deg: tuple[float, ...] | None = (
        None  # doubted: the crank read the zeros were taken at (a camera still at that pose agrees with itself)
    )
    kind: str = DOUBT  # doubted: which kind of doubt (REMEDIES): its remedy is the refusal's

    def __post_init__(self) -> None:
        if self.state == TRUSTED:
            if self.source not in SOURCES or self.rev is None:
                raise ValueError(
                    "trusted zeros name their source and rev: only a camera still verifying the zeros trusts them"
                )
            if self.reason or self.legs or self.pose_deg is not None:
                raise ValueError("trusted zeros carry no doubt reason")
        elif self.state == DOUBTED:
            if not self.reason:
                raise ValueError("doubted zeros name their reason")
            if self.kind not in REMEDIES:
                raise ValueError(f"unknown doubt kind {self.kind!r}: one of {', '.join(REMEDIES)}")
        else:
            raise ValueError(f"unknown zeros state {self.state!r}")

    def refusal(self) -> str | None:
        """What motion says: None when trusted; doubted refuses, with its reason and the one remedy."""
        if self.state == TRUSTED:
            return None
        return REFUSAL.format(reason=self.reason, remedy=REMEDIES[self.kind][0])

    def to_doc(self) -> dict:
        if self.state == TRUSTED:
            return {"state": TRUSTED, "source": self.source, "rev": self.rev}
        return {
            "state": DOUBTED,
            "reason": self.reason,
            "legs": list(self.legs),
            "rev": self.rev,
            "pose_deg": None if self.pose_deg is None else list(self.pose_deg),
        }

    @classmethod
    def from_doc(cls, doc: dict) -> Zeros:
        """The machine's zeros from a store document (its `zeros` block). No block: never written, doubted. A block with no state: doubted
        (the store predates the state). A trusted block that does not name a known writer and rev: doubted, the error as the reason."""
        z = doc.get("zeros")
        if not isinstance(z, dict):
            return cls(DOUBTED, reason=NO_ZEROS)
        state = z.get("state")
        try:
            if state == TRUSTED:
                return cls(TRUSTED, source=z.get("source"), rev=z.get("rev"))
            if state == DOUBTED:
                pose = z.get("pose_deg")
                return cls(
                    DOUBTED,
                    reason=str(z.get("reason") or NO_ZEROS),
                    legs=tuple(int(i) for i in z.get("legs") or ()),
                    rev=z.get("rev"),
                    pose_deg=None if pose is None else tuple(float(x) for x in pose),
                )
        except (TypeError, ValueError) as e:
            return cls(DOUBTED, reason=f"invalid zeros state: {e}")
        if state is None:
            return cls(DOUBTED, reason=STATE_MISSING)
        return cls(DOUBTED, reason=f"unknown zeros state {state!r}")


# The move-home speed cap under the turns-proven state (host/cal/zerogate.py). With the fraction unproven, a crank that slips inside one detection
# time is undetectable by the camera; the cap keeps that slip smaller than the space error ball (E = 1.5 mm, space/error.py; docs/architecture.md):
#   cap = E_DEG / T_detect,  E_DEG = degrees(E_BALL_MM / CRANK_LEN_MM)  (the ball's angle at the crank arm)
#   T_detect = RECOVERY_EVIDENCE_MAX_S + CAMERA_AGE_BOUND_S
E_BALL_MM = 1.5  # the space error ball's e (space/error.py ERR; docs/architecture.md)
CRANK_LEN_MM = float(
    json.loads(hardware_json().read_text())["crank_len"]
)  # the built crank (cad/hardware.json crank_len)
# Optical flash measurements: 69.936 ms mean + 2.33 × 14.895 ms scatter, rounded up.
CAMERA_AGE_BOUND_S = 0.105
# Expiry is measured from the receipt stamp; the mechanical cap also budgets capture to receipt.
RECOVERY_EVIDENCE_MAX_S = 0.30
E_DEG = math.degrees(E_BALL_MM / CRANK_LEN_MM)
# The whole-turn test's fraction bound (SAFE_DEG = TURN/2, host/calrun/zerocheck.py): the largest one-event belt tooth slip in crank degrees (stage 2,
# the 80-tooth crank pulley: 360/80, docs/mechanics.md §1), the rest-pose model error, and the camera's still-to-still precision p99 at rest (felix
# sp2-state/board/visionlog.jsonl, 12-17: 382 trusted at-rest stills, 28 poses, 1548 leg samples; p50 0.005°, max 0.506°). Precision, not accuracy.
TOOTH_CRANK_DEG = 360.0 / 80
CAMERA_PRECISION_DEG = 0.238


def detect_s(camera_age_s: float | None) -> float | None:
    """The camera alarm window at the configured rate and capture-to-receipt bound."""
    return None if camera_age_s is None else RECOVERY_EVIDENCE_MAX_S + camera_age_s


def home_cap_deg_s(camera_age_s: float | None = CAMERA_AGE_BOUND_S) -> float | None:
    """The crank-speed limit for recovery under live camera and daemon authorization."""
    t = detect_s(camera_age_s)
    return None if t is None else E_DEG / t


def home_refusal(rate_deg_s: float | None, cap: float | None) -> str | None:
    """Why a move home at this planned crank rate is refused under the cap, or None. An unknown rate is refused too."""
    if cap is None:
        return (
            "move home refused: the speed cap is not measured (camd's frame age bound): "
            "the whole turns are proven, the crank speed is not"
        )
    if rate_deg_s is None or rate_deg_s > cap:
        got = "unknown" if rate_deg_s is None else f"{rate_deg_s:.2f}"
        return f"move home refused: planned crank rate {got} deg/s is over the cap {cap:.2f} deg/s (E {E_DEG:.2f}° / T_detect)"
    return None


def still_proves_turns(e_deg: Iterable[float], safe_deg: float) -> bool:
    """A camera still at rest that puts every leg less than SAFE_DEG off proves the whole turns (none is in doubt), not the fraction."""
    return all(abs(float(x)) < safe_deg for x in e_deg)


def power_lost(prev: tuple[str, int], cur: tuple[str, int]) -> bool:
    """Observed power loss between two reads of (state, qok): the motor supply dropped or the board reset (a state that was not off is now off),
    or a leg's read dropped (a drive reset or a re-adopt). No command is needed for it."""
    (ps, pq), (cs, cq) = prev, cur
    return (ps != "off" and cs == "off") or (pq & ~cq) != 0


@runtime_checkable
class TurnsProvenHolder(Protocol):
    """The machine that carries the turns-proven state: the rtcore machine (host/rtclient/machine.py). Only one that admits Enable under the
    state takes it (admits_turns_proven); the Python machine and the emulator carry neither field, so they never take it."""

    admits_turns_proven: bool
    # in memory only (a hub restart clears it); ended by the keeper's events and the rtcore machine's commands
    turns_proven: bool
    # counts every end of the state: a proof taken across an end is void (prove_turns_unless_ended)
    turns_epoch: int

    def end_turns_proven(self) -> None:
        """Ends the state and counts the end. The machine does it itself, so the rtcore client does not import this module."""

    def prove_turns(self, proven: bool, epoch: int) -> None:
        """Sets the state unless an end counted since `epoch` (the count a check read before its still). The count and the set happen under one
        lock on the machine, so no end lands between them."""


class ZeroTrust(StrEnum):
    """What the camera has established about the current encoder calibration."""

    UNCONFIRMED = "unconfirmed"
    WHOLE_TURNS = "whole_turns"
    HOME_VERIFIED = "home_verified"


class ZeroEvidence(Protocol):
    zeros_unverified: str | None
    zeros_injected: str | None


@runtime_checkable
class RecoveryMotion(Protocol):
    recovery_epoch: int | None


def recovering(mode: object) -> bool:
    """Whether this mode is a Home move bound to the camera's whole-turn proof."""
    return isinstance(mode, RecoveryMotion) and mode.recovery_epoch is not None


def trust_of(machine: ZeroEvidence) -> ZeroTrust:
    """Read the durable doubt and the live camera proof as one trust level."""
    if machine.zeros_injected is not None:
        return ZeroTrust.UNCONFIRMED
    if machine.zeros_unverified is None:
        return ZeroTrust.HOME_VERIFIED
    if isinstance(machine, TurnsProvenHolder) and machine.admits_turns_proven and machine.turns_proven:
        return ZeroTrust.WHOLE_TURNS
    return ZeroTrust.UNCONFIRMED


def end_turns_proven(m: object) -> None:
    """Ends the state on a machine that carries it: the machine counts the end (its own end_turns_proven)."""
    if isinstance(m, TurnsProvenHolder):
        m.end_turns_proven()


def turns_epoch(m: object) -> int:
    """The count of ends of the state on a machine that carries it (0 on any other)."""
    return m.turns_epoch if isinstance(m, TurnsProvenHolder) else 0


def prove_turns_unless_ended(m: object, proven: bool, epoch: int) -> None:
    """Sets the state from a check that read `epoch` before its still; void if an end ran since. The machine counts and sets under its own lock,
    so an end cannot race the set (review #1030: a lock-free count could collapse two ends into one)."""
    if isinstance(m, TurnsProvenHolder):
        m.prove_turns(proven, epoch)
