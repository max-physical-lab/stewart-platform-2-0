"""A trusted judged still on the vision thread (host/camera/visioncal.py VisionCal: one() takes the still, record() keeps its row). The
calibration's two stills and verify (host/camera/visionzero.py), and the zeros check (host/calrun/zerocheck.py), take it here: one leaf
module, so the calibration writes never import the camera's calibration job (host/camera/visionzero.py imports it from here)."""

from __future__ import annotations

TRIES = 3  # stills tried for each one taken (a still the plate's motion spoiled: "the plate moved: no still")


def trusted_still(vc, label: str) -> dict:
    """A trusted judged still (its row recorded), or ValueError saying why none was taken."""
    why = None
    for k in range(TRIES):
        if vc.stopping():  # (each still waits up to ACQUIRE_S: a stop does not wait out the rest)
            raise ValueError(f"{label}: stopped")
        vc.step(label if k == 0 else f"{label} (again: {why})", 0, 1)
        row = vc.one()
        vc.record(row)
        if row["ok"] and row["trusted"]:
            return row
        why = row["why"] or f"rms {row['rms_px']} px past the trust limit"
    raise ValueError(f"{label}: no trusted still in {TRIES} tries ({why})")
