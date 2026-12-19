"""The landing state's recording: daemon reads and camera corners at rest after H5."""

from __future__ import annotations

from host.calrun.runfiles import need_camera, session_of, write_run

HOMING_S = 3.0  # s the landed plate is read still (the homing frames: well over calmarks.MIN_FRAMES at 120 fps)


def homing(live, page, msg: dict, capture) -> dict:
    """Capture daemon reads and camera frames through the supplied callback, then write the landing document.

    Refused unless the drives are off and the session has a camera. The capture lasts HOMING_S seconds.
    """
    from host.calrun import calmarks  # lazy: keeps host.server startup unchanged

    s = session_of(live)
    if s.status().state != "off":
        raise ValueError(
            f"homing: the machine is {s.status().state}: the drives must be off (the plate rests on the blocks: H5 released it)"
        )
    need_camera(live)
    epoch = live.admitted_epoch()
    run = capture(live, s, epoch, HOMING_S)
    doc = calmarks.homing_doc(run.read_q, run.frame_px)
    live.stops.precheck(epoch)
    return {"file": str(write_run("homing.json", doc)), "frames": doc["frames"]}
