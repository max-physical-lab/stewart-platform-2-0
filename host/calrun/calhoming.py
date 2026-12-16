"""The landing state's recording (the homing recipe): the plate at rest on the blocks after H5 with the drives off, read by a
tap of the host for HOMING_S s (nothing moves): homing JSON, the encoders' crank angles and the board's corners (ident/step_homing.py)."""

from __future__ import annotations

from host.calrun.runfiles import need_camera, session_of, write_run

HOMING_S = 3.0  # s the landed plate is read still (the homing frames: well over calmarks.MIN_FRAMES at 120 fps)


def homing(live, page, msg: dict) -> dict:
    """The landing state: refused unless the drives are off and the session has a camera; then the tap runs HOMING_S s and homing JSON is
    written from it (calmarks.homing_doc). `page` and `msg` are the recorder's; the capture is the same for any page."""
    from host.calrun import calmarks  # lazy: keeps host.server startup unchanged
    from host.tapes.runlog import (
        Recorder,
    )  # the tap the other recordings use (host/tapes/runlog.py)  # lazy: defers cv2/numba

    s = session_of(live)
    if s.status().state != "off":
        raise ValueError(
            f"homing: the machine is {s.status().state}: the drives must be off (the plate rests on the blocks: H5 released it)"
        )
    need_camera(live)
    tap = Recorder()
    with s.runner.lock:
        tap.attach(s.host, s.machine)
    s.clock.sleep(HOMING_S)
    with s.runner.lock:  # (the tap comes off under the lock, as the recordings' detach does)
        s.host.__dict__.pop("tick", None)
        s.host.__dict__.pop("frame", None)
    run = tap.run()
    doc = calmarks.homing_doc(run.read_q, run.frame_px)
    return {"file": str(write_run("homing.json", doc)), "frames": doc["frames"]}
