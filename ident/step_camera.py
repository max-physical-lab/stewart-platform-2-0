"""Step 8: the camera's noise, intrinsics (focal scale, principal point) and extrinsics (where it is), resected from the plate's
marker pattern at the 24 poses `calibrate.CAM_POSES` (docs/bringup.md §4, §4.1; ident/camera.py, host/cal/extrinsics.py).
The rim cameras' jig fit (`extrinsics.solve_ext`) needs the jig and the rim cameras, which the machine does not have yet (H1, H2): [open].
"""

from __future__ import annotations

import numpy as np

from core import durable
from host.cal import calibrate as C
from host.cal import extrinsics as X
from host.cal.calfile import Outcome
from .camera import noise_px
from .ctx import Ctx
from host.sense.marker import MARKS
from core.profile import smoothstep

RMS_PASS, RMS_WARN = (
    0.3,
    0.6,
)  # px: the accept line; what the real machine is expected to leave (plate pose 0.07 mm ~ 0.3 px, §4.1)
SUBSET_MM = (
    0.3  # plate-plane disagreement of two fits from different pose subsets: below it the model is not missing something
)
NOISE_PASS, NOISE_WARN = (
    1.0,
    2.0,
)  # px rms: Balance tolerates 0.2-1.0, 1-2 degrades, 2-4 breaks (bringup.md §7): above is hardware / light
EYE_WARN, EYE_FAIL, TURN_WARN, TURN_FAIL = (
    10.0,
    30.0,
    3.0,
    10.0,
)  # mm, deg: the CAD places it to a few mm and tenths of a degree
F_WARN, F_FAIL = (
    0.03,
    0.15,
)  # focal scale |eps|: 0.15+ is "102 deg diagonal vs horizontal" (the user's open item #2), not a fit
N_FRAMES_MIN = 50
RECIPE = (
    "Plate level after `zero` (the host trims by its Cal), marker pattern lit. (1) For each of the 24 poses of host.cal.calibrate.CAM_POSES\n"
    "(`uv run python -m ident.bringup camera --plan`): move there in 1 s, hold 1.5 s, and average the marker pixels over the last ~0.65 s\n"
    "of each hold. Write <dir>/runs/camera_holds.npz = poses (24, 6: the host's setpoints), px (24, 5, 2), frames (24,: the count averaged).\n"
    "(2) A still plate at home >= 50 frames after it settled: Recorder + RunLog.save -> <dir>/runs/camera_still.npz."
)


def record_camera(ctx: Ctx) -> None:
    from . import sim  # lazy: defers coal/mujoco/numba/scipy

    w, z = ctx.world, ctx.zero
    obs, _, _ = sim.hold_markers(w, C.CAM_POSES, cal=z)
    frames = np.full(len(obs), max(1, int(0.65 * w.camera.fps)))  # (the hold's last 0.65 s at the camera's rate)
    durable.write_file(
        ctx.path("camera_holds.npz"),
        lambda f: np.savez_compressed(
            f, poses=np.array([sp for sp, _ in obs]), px=np.array([px for _, px in obs]), frames=frames
        ),
    )
    run, _, _ = sim.stream_marked(w, lambda t: C.HOME * smoothstep(t), 3.0, MARKS, z)
    run.save(ctx.path("camera_still.npz"))


def analyse_camera(ctx: Ctx) -> Outcome:
    from host.tapes.runlog import RunLog  # lazy: defers cv2/numba

    d = np.load(ctx.need("camera_holds.npz", RECIPE))
    still = RunLog.load(ctx.need("camera_still.npz", RECIPE))
    o = Outcome(runs=["runs/camera_holds.npz", "runs/camera_still.npz"])
    cam0 = ctx.camera
    poses, px, n = d["poses"], d["px"], d["frames"]
    seen = (
        np.isfinite(px).sum(axis=(1, 2)) >= 6
    )  # a pose's coordinates: six needed, three ChArUco corners (host/sense/marker.py pose_from_pixels)
    o.check(
        "board in view at every pose (>= 3 corners)",
        int(seen.sum()),
        f"== {len(poses)}",
        bool(seen.all()),
        note="a pose where the board is out of view: the board's placement is the user's (§8 #3)",
    )
    if not seen.all():
        return o
    sd = 0.3 / np.sqrt(float(n.mean()))
    obs = list(zip(poses, px, strict=True))
    delta, cov, rms = X.solve(cam0, obs, sd_px=sd)
    half = (X.solve(cam0, obs[0::2], sd_px=sd)[0], X.solve(cam0, obs[1::2], sd_px=sd)[0])
    sub = X.plate_error(X.moved(cam0, half[0]), X.moved(cam0, half[1]))["rms"]
    after = X.plate_error(X.moved(cam0, delta), cam0)["rms"]  # what the unfitted (rig) camera would have missed by
    start = still.tick_t[0] + 1.6
    noise = noise_px(still, start, still.tick_t[-1])
    nf = sum(
        1 for t, f in zip(still.frame_t, still.frame_px, strict=True) if start <= t < still.tick_t[-1] and f is not None
    )
    o.under(
        "residual (px rms)",
        rms,
        RMS_PASS,
        warn_at=RMS_WARN,
        note="the plate pose from level (0.07 mm ~ 0.3 px) is most of it on the real machine",
    )
    o.under(
        "two pose subsets disagree on the plate plane (mm rms)",
        sub,
        SUBSET_MM,
        note="above: the model (not the data) is missing something: lens distortion / acrylic (§8 #9)",
    )
    o.under(
        "camera noise (px rms)",
        noise,
        NOISE_PASS,
        warn_at=NOISE_WARN,
        note="above 2 px it is the hardware or the light, not bring-up",
    )
    o.check("still frames used", nf, f">= {N_FRAMES_MIN}", nf >= N_FRAMES_MIN)
    eye, turn, f = float(np.linalg.norm(delta[:3])), float(np.linalg.norm(delta[3:6])), float(abs(delta[6]))
    o.under("eye offset from the rig (mm)", eye, EYE_WARN, warn_at=EYE_FAIL)
    o.under("turn from the rig (deg)", turn, TURN_WARN, warn_at=TURN_FAIL)
    o.under(
        "focal scale |eps|",
        f,
        F_WARN,
        warn_at=F_FAIL,
        note="large: 102 deg diagonal vs horizontal (the user's open item #2) decides it",
    )
    o.values = {
        "delta": delta.tolist(),
        "rms_px": rms,
        "subset_mm": sub,
        "rig_camera_misses_by_mm": after,
        "noise_px": noise,
        "sd": np.sqrt(np.diag(cov)).tolist(),
    }
    o.sections = {
        "camera": {
            "delta": delta.tolist(),
            "cov": cov.tolist(),
            "rms_px": rms,
            "subset_mm": sub,
            "noise_px": noise,
            "noise_d_px": None,
            "f_scale": float(delta[6]),
            "principal_point_px": delta[7:9].tolist(),
            "poses": len(poses),
        }
    }
    o.next = [
        "Rim cameras (H1/H2) are not on the machine: their jig fit (extrinsics.solve_ext) is not part of this run. [open] §8 #8.",
        "Next: validate (the scripts, the balance cases and the second tap against the sim).",
    ]
    return o
