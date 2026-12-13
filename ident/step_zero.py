"""Step 5: the encoders' zero error, by the camera (docs/bringup.md §2). The one producer of `zero` is the vision zero (host/camera/visionzero.py):
two trusted stills of the plate at rest, each leg's error (the crank the camera sees minus the crank the encoder reads), which must agree
(camnoise.AGREE_DEG); the zero is their mean. The sim records the stills the camera model gives (the hidden zero error plus one still's noise,
camnoise.SIGMA_STILL_DEG: the sim's camera is its own model, so it has none of the real camera model's residual, zerocheck.MODEL_RESIDUAL_DEG).
"""

from __future__ import annotations

import numpy as np

from core import durable
from host.cal import calibrate as C
from host.cal.calfile import Outcome
from host.cal.camnoise import AGREE_DEG, SIGMA_STILL_DEG, SIGMA_STILL_RAD
from .ctx import Ctx

N_STILLS = 2  # visionzero's two stills
TILT_DEG = 0.1  # the target: residual tilt 1 sigma over the test poses
GATE_MM, GATE_DEG = 0.5, 0.12  # plate pose, 1 sigma over the test poses
CRANK_SD_DEG = 0.25  # Catch's pingpong tolerance on a crank's zero (half of it, 0.125, is the aim: a warning)
RECIPE = (
    "Plate at rest at home, camera on, the legs not yet re-zeroed by the camera: the Calibrate window's Vision mode (host/camera/visionzero.py)\n"
    "takes two trusted stills. Write <dir>/runs/zero_stills.npz with e_deg (2, 6): per still, each leg's error in degrees (the crank the camera\n"
    "sees minus the crank the encoder reads, `e_deg` of the still)."
)


def still_errors(w) -> np.ndarray:
    """(2, 6) deg: the two stills the sim's camera gives of the machine `w` before any re-zero (its hidden zero error plus one still's noise)."""
    return np.degrees(w.zero + np.random.default_rng(w.seed + 7919).normal(0.0, SIGMA_STILL_RAD, (N_STILLS, 6)))


def cal_of(e_deg: np.ndarray) -> C.Cal:
    """The zero the stills give (their mean, rad) and its covariance (one still's sd over the number of stills)."""
    return C.Cal(np.radians(e_deg.mean(axis=0)), np.eye(6) * SIGMA_STILL_RAD**2 / len(e_deg), len(e_deg))


def record_zero(ctx: Ctx) -> None:
    e = still_errors(ctx.world)
    durable.write_file(ctx.path("zero_stills.npz"), lambda f: np.savez_compressed(f, e_deg=e))


def analyse_zero(ctx: Ctx) -> Outcome:
    d = np.load(ctx.need("zero_stills.npz", RECIPE))
    e_deg = np.asarray(d["e_deg"], float)
    o = Outcome(runs=["runs/zero_stills.npz"])
    o.check("stills", len(e_deg), f"== {N_STILLS}", len(e_deg) == N_STILLS, note="visionzero takes two")
    if len(e_deg) != N_STILLS:
        return o
    spread = float(np.abs(e_deg[0] - e_deg[1]).max())
    o.under("two stills agree, worst leg (deg)", spread, AGREE_DEG, note="above: the plate or the board moved between them; take them again")
    if spread > AGREE_DEG:
        return o
    cal = cal_of(e_deg)
    z, cov = cal.zero, cal.cov
    c = C.check(ctx.ik, cal)
    sd = np.degrees(np.sqrt(np.diag(cov)))
    o.under("residual tilt, 1 sigma over the test poses (deg)", c["tilt_deg"], TILT_DEG)
    o.under("residual plate position (mm)", c["pos_mm"], GATE_MM)
    o.under("residual plate attitude (deg)", c["rpy_deg"], GATE_DEG)
    o.under(
        "crank zero sd, worst (deg)",
        float(sd.max()),
        CRANK_SD_DEG,
        warn_at=1.0,
        note=f"one still's sd is {SIGMA_STILL_DEG} deg; half of Catch's tolerance (0.125) is the aim",
    )
    worst = float(np.degrees(np.abs(z)).max())
    o.check("zero error plausible (largest, deg)", worst, "<= 3.4 (2 sigma of the prior)", worst <= 3.4, warn=True)
    o.values = {**c, "zero_deg": np.degrees(z).tolist(), "sd_deg": sd.tolist(), "stills": N_STILLS, "spread_deg": spread}
    o.sections = {"zero": z.tolist(), "zero_cov": cov.tolist(), "vision_zero": {"stills": N_STILLS, "spread_deg": spread, **c}}
    o.next = ["Next: servo. Dry runs first (scale 0.25, then 0.5), check the peak motor speed; plate level, hand on the supply, 0x9D at 129 deg."]
    return o
