"""The machine's zeros: one state for the whole machine, read by the Enable gate and by status (the calibration rewrite, phases 1–2).

`trusted(source, rev)`: a camera still verified the zeros the board vision calibration wrote, at the store rev of that verification.
`doubted(reason, legs)`: the zeros may be wrong, or were never verified. The state is the machine's, not a leg's, because the one remedy
recalibrates every leg: place the board and run the board calibration. Doubted refuses Enable and names that remedy. A zero with no writer
is not a zero: a trusted state always names its source and rev. A store block with no state is doubted, never trusted: there is no legacy
reader: the one-shot migration of the old marker is retired (#1038, every store a hub opens names a state)."""

from __future__ import annotations

from dataclasses import dataclass

TRUSTED = "trusted"
DOUBTED = "doubted"

VISION = "vision"  # the camera still that verifies the board calibration's zeros (the only writer of a trusted state)
SOURCES = (VISION,)

NO_ZEROS = "no zeros written yet: the board calibration has not run"
STATE_MISSING = "the zeros block has no state: the store predates the zeros state (calibrate from the board)"
MIGRATED_UNVERIFIED = "migrated: the zeros were not verified by a camera still after their last zero write"
# The kinds of doubt, and the one table of what each names as its remedy: the words the refusal and readiness show, and the host.client command
# that resolves it. A real doubt is lifted by a camera still or the board's vision calibration; an injected one (a live test's, calrun.zeros.inject)
# by calrun.zeros.clear alone. No other module owns these texts.
DOUBT = "doubt"
INJECTED = "injected"
REMEDIES: dict[str, tuple[str, str]] = {
    DOUBT: (
        "place the board and run the board vision calibration (calrun.vision.apply)",
        "uv run python -m host.client cal vision-apply",
    ),
    INJECTED: (
        "run `cal zeros-clear` (calrun.zeros.clear): this doubt is injected, and only that clears it",
        "uv run python -m host.client cal zeros-clear",
    ),
}
# The text Enable and status show for a doubted zero (the agentbench grader imports it): {reason} is the doubt's reason, {remedy} its kind's remedy.
REFUSAL = "enable refused: zeros doubted ({reason}): {remedy}"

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
        f"the only actions allowed are {allowed} (move home at most at the speed cap); a camera still near home then verifies the zeros"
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
                    "trusted zeros name their source and rev: only a camera still verifying the board calibration trusts zeros"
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
        """What Enable says: None when trusted; doubted refuses, with its reason and the one remedy."""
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
