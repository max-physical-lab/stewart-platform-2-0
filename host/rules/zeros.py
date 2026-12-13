"""The machine's zeros: one state for the whole machine, read by the Enable gate and by status (the calibration rewrite, phase 1).

`trusted(source, rev)`: the zeros the board vision calibration wrote, at the store rev it wrote them. `doubted(reason, legs)`: a detector says the
zeros may be wrong. The state is the machine's, not a leg's, because the one remedy recalibrates every leg: place the board and run the board
calibration. Doubted refuses Enable and names that remedy. A zero with no writer is not a zero: a trusted state always names its source and rev."""

from __future__ import annotations

from dataclasses import dataclass

TRUSTED = "trusted"
DOUBTED = "doubted"

BOARD = "board"  # the board vision calibration (calrun.vision.apply): the only writer of zeros
SOURCES = (BOARD,)

NO_ZEROS = "no zeros written yet: the board calibration has not run"
REMEDY = "place the board and run the board vision calibration (calrun.vision.apply)"


@dataclass(frozen=True)
class Zeros:
    state: str
    source: str | None = None  # trusted: the writer (SOURCES)
    rev: int | None = None  # trusted: the store rev the zeros were written at
    reason: str = ""  # doubted: why, as the detector said it
    legs: tuple[int, ...] = ()  # doubted: the legs the detector named (the remedy does not depend on them)

    def __post_init__(self) -> None:
        if self.state == TRUSTED:
            if self.source not in SOURCES or self.rev is None:
                raise ValueError("trusted zeros name their source and rev: only the board calibration writes zeros")
            if self.reason or self.legs:
                raise ValueError("trusted zeros carry no doubt reason")
        elif self.state == DOUBTED:
            if not self.reason:
                raise ValueError("doubted zeros name their reason")
        else:
            raise ValueError(f"unknown zeros state {self.state!r}")

    def refusal(self) -> str | None:
        """What Enable says: None when trusted; doubted refuses, with its reason and the one remedy."""
        if self.state == TRUSTED:
            return None
        return f"enable refused: zeros doubted ({self.reason}): {REMEDY}"

    def to_doc(self) -> dict:
        if self.state == TRUSTED:
            return {"state": TRUSTED, "source": self.source, "rev": self.rev}
        return {"state": DOUBTED, "reason": self.reason, "legs": list(self.legs)}

    @classmethod
    def from_doc(cls, doc: dict) -> Zeros:
        """The machine's zeros from a store document: a store with no zeros written is doubted, never trusted."""
        z = doc.get("zeros")
        if not isinstance(z, dict):
            return cls(DOUBTED, reason=NO_ZEROS)
        if z.get("state") == TRUSTED:
            return cls(TRUSTED, source=z.get("source"), rev=z.get("rev"))
        return cls(DOUBTED, reason=str(z.get("reason") or NO_ZEROS), legs=tuple(int(i) for i in z.get("legs", ())))
