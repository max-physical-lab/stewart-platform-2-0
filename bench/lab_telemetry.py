"""Feedback acquisition: the G474 polls 0x31 on its own timer (bridge `P`), replies arrive with board timestamps; independent of the trajectory."""
from __future__ import annotations

import time

from .lab_measure import Kinematics
from .servo import AXIS_PER_REV

DISPLAY_US = 10000  # one plotted point (with a speed over that baseline) per 10 ms of board time; every reply is in the recording


def collect(osc, drive, ticket, rec, t0):
    rig, br = osc.rig, osc.rig.br
    cid, read_hz = osc.cid, osc.config.get("read_hz", rig.read_hz)
    board_t0 = osc.board_t0_us
    estimate = Kinematics(AXIS_PER_REV, rig.ratio)
    next_enable, last_rx, last_disp = time.monotonic() + 0.5, time.monotonic(), None
    prev_pos_t = prev_speed_t = None
    seq = br.frame_seq()
    try:
        br.poll(cid, drive.frame(0x31), max(500, round(1e6 / read_hz)), int(osc.config["duration"] * read_hz * 1.3) + 20)
        while not ticket.cancelled.is_set():
            frames, seq = br.frames_since(seq, cid, 0x31, 0.02)
            now = time.monotonic()
            if frames:
                last_rx = now
            elif now - last_rx > 0.3:  # the board polls on its own: silence means the drive (or the bus) stopped answering
                rec.emit({"kind": "sample_gap", "elapsed_s": now - t0, "source": "position_0x31"})
                osc.telemetry_error = "feedback lost"
                ticket.cancelled.set()
                break
            for t_us, raw in frames:
                if len(raw) != 8:
                    continue
                p = int.from_bytes(raw[1:7], "big", signed=True)
                t = (t_us - board_t0) / 1e6
                angle = rig.deg(p + rig.off[cid])
                osc.reads += 1
                point = {"t": t, "angle": angle, "position_counts": p, "position_board_us": t_us, "speed": None, "accel": None, "drive_speed": None}
                if last_disp is None or t_us - last_disp >= DISPLAY_US:
                    last_disp = t_us
                    speed, acc = estimate.sample(t_us, p)
                    speed_t = None if speed is None or prev_pos_t is None else (t + prev_pos_t) / 2
                    accel_t = None if acc is None or speed_t is None or prev_speed_t is None else (speed_t + prev_speed_t) / 2
                    prev_pos_t, prev_speed_t = t, speed_t
                    point |= {"speed": speed, "accel": acc, "speed_t": speed_t, "accel_t": accel_t}
                    with osc.guard:
                        osc.data.append(point)
                rec.emit({"kind": "sample", **point})
            with rig.lock:
                st = rig.state.get(cid)
                if st is not None and frames:
                    st["axis"] = p
                    st["deg"] = angle
                    st["ok"] = True
                    st["seen"] = time.monotonic()
            if now >= next_enable:
                next_enable = now + 0.5
                en = drive.sample(0x3A, ticket.cancelled)
                if ticket.cancelled.is_set():
                    break
                if not en or len(en[1]) < 3 or en[1][1] != 1:
                    osc.telemetry_error = "drive not enabled or state unavailable"
                    ticket.cancelled.set()
                    break
    except Exception as exc:
        osc.telemetry_error = f"feedback error: {exc}"
        ticket.cancelled.set()
    finally:
        try:
            br.poll_stop(cid, drive.frame(0x31))
        except Exception:
            pass
