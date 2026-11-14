"""One-drive bench trajectory and sampled feedback; all angles are output-shaft degrees."""
from __future__ import annotations

import math
import threading
import time
from collections import deque

from .lab_telemetry import collect
from .lab_trajectory import reference
from .servo import F5_MAX_SPEED


def trajectory(t: float, center: float, amplitude: float, omega: float) -> tuple[float, float, float]:
    phase = omega * t
    return (center + amplitude * math.sin(phase), amplitude * omega * math.cos(phase),
            -amplitude * omega * omega * math.sin(phase))


class Oscillation:
    """Send a sinusoidal F5 reference and sample the drive, never invent missing samples."""

    def __init__(self, rig):
        self.rig = rig
        self.cancel = threading.Event()
        self.guard = threading.Lock()
        self.active = False
        self.data = deque(maxlen=3000)  # plotted points (10 ms apart): 30 s
        self.targets = deque(maxlen=12000)
        self.status = "idle"
        self.cid = None
        self.config = {}
        self.sent = 0
        self.first_sent = None
        self.last_sent = None
        self.run_id = None
        self.skipped = 0
        self.max_interval_error_ms = None
        self.telemetry_error = ""
        self.record = None
        self.board = {}
        self.board_t0_us = 0
        self.reads = 0  # the G474's own stream stats (enqueue lateness vs its tick grid)

    def start(self, cid, amp, omega, duration, profile="sine", omega_end=None, rise: float = 0, fall: float = 0, axis_unit="output"):
        try:
            amp, omega, duration = map(float, (amp, omega, duration))
            rise, fall = float(rise), float(fall)
            omega_end = omega if omega_end is None else float(omega_end)
        except (TypeError, ValueError):
            return "invalid oscillation parameters"
        if (profile not in ("step", "sine", "sweep") or axis_unit not in ("motor", "output") or not all(math.isfinite(x) for x in (amp, omega, duration, omega_end, rise, fall, amp * omega_end * omega_end))
                or not (amp > 0 and omega > 0 and omega_end > 0 and duration > 0 and 0 <= rise <= duration and 0 <= fall <= duration and rise + fall <= duration)):
            return "invalid parameters: amplitude, omega and duration must be positive numbers; rise and fall must fit within duration"
        rig = self.rig
        warnings: list[str] = []
        with self.guard:
            if self.active:
                return "oscillation already running"
            ticket = rig.lab.begin("experiment")
            if ticket is None:
                return "device busy: stop or wait before starting"
            started = False
            rec = None
            try:
                hz = rig.command_hz
                config = {"id": cid, "amplitude": amp, "omega": omega, "omega_end": omega_end,
                          "hz": hz, "duration": duration, "profile": profile, "rise": rise, "fall": fall, "axis_unit": axis_unit,
                          "lead": getattr(rig, "lead_s", 0.0), "ff": getattr(rig, "ff_s2", 0.0), "dither": getattr(rig, "dither_deg", 0.0), "dither_hz": getattr(rig, "dither_hz", 0.0), "read_hz": getattr(rig, "read_hz", 400.0)}
                rec = rig.begin_record(config)
                with rig.lock:
                    if ticket.cancelled.is_set():
                        return "stopped"
                    s = rig.servos.get(cid)
                    if s is None:
                        return f"ID{cid} not found"
                    if s.enabled() != 1:
                        return f"ID{cid} not enabled"
                    if ticket.cancelled.is_set():
                        return "stopped"
                    if not rig.synced[cid] and (why := rig.sync(cid, s, ticket)):
                        return why
                    pos = s.pos()
                    if pos is None:
                        return f"ID{cid} no position reply"
                    center = rig.deg(pos + rig.off[cid])
                    if abs(rig.axis(center)) + rig.axis(amp) + abs(rig.off[cid]) > 8_300_000:  # F5's target is a signed 24-bit count
                        warnings.append("target beyond the drive's ±512 motor turns (24-bit F5 target): it will wrap")
                if not rig.lab.running(ticket):
                    return "stopped"
                self.cancel = ticket.cancelled
                self.data.clear()
                self.targets.clear()
                self.sent, self.first_sent, self.last_sent = 0, None, None
                self.skipped = 0
                self.max_interval_error_ms = None
                self.telemetry_error = ""
                self.cid = cid
                self.run_id = rec.id
                self.record = rec
                self.config = {**config, "center": center}
                rec.meta["config"]["center"] = center
                self.active, self.status = True, "running"
                threading.Thread(target=self.run, args=(s, ticket, rec), daemon=True).start()
                started = True
            finally:
                if not started:
                    failure = ""
                    try:
                        if rec is not None:
                            rig.finish_record(rec, "not_started")
                    except Exception as exc:
                        failure = f"recording failed: {exc}"
                        raise
                    finally:
                        rig.lab.finish(ticket, failure)
        return f"ID{cid} oscillation started" + "".join(f" · warning: {w}" for w in warnings)

    def stop(self):
        self.cancel.set()

    def snapshot(self):
        with self.guard:
            rate = self.config.get("hz") if self.active else None
            all_targets, samples = list(self.targets), list(self.data)
            # The full-rate stream is in events.jsonl.gz. Sending thousands of
            # points every 250 ms steals CPU and delays the command thread.
            stride = max(1, (len(all_targets) + 499) // 500)
            targets = all_targets[::stride]
            if all_targets and targets[-1] is not all_targets[-1]:
                targets.append(all_targets[-1])
            valid = [s["t"] for s in samples if s.get("angle") is not None]
            feedback_hz = self.reads / valid[-1] if valid and valid[-1] > 0.2 else None  # every 0x31 reply, not just the plotted ones
            board = dict(self.board)
            board.pop("hist_us", None)
            repeated = []
            for point in reversed(samples):
                if point.get("drive_speed") is None or (repeated and point["drive_speed"] != repeated[-1]["drive_speed"]):
                    break
                repeated.append(point)
            speed_repeated = (len(repeated) > 1 and repeated[0]["t"] - repeated[-1]["t"] >= 1.0
                              and abs(repeated[0].get("position_counts", 0) - repeated[-1].get("position_counts", 0)) >= 16)
            return {"active": self.active, "status": self.status, "id": self.cid, "run_id": self.run_id,
                    "config": dict(self.config), "samples": samples, "targets": targets, "actual_hz": rate,
                    "feedback_hz": feedback_hz, "board": board,
                    "skipped": board.get("underruns", 0), "speed_repeated_while_moving": speed_repeated}

    def run(self, s, ticket, rec):
        """The board sends the F5s on its own timer grid; this thread only keeps its ring filled ahead of time."""
        rig = self.rig
        cfg = self.config
        br = rig.br
        period = max(20, round(1e6 / cfg["hz"]))
        total = int(cfg["duration"] * 1e6 / period) + 1
        lookahead = max(6, min(600, int(0.15e6 / period)))  # ticks buffered on the board (about 150 ms: what still plays if the host dies, before the 100 ms hold and the brake)
        reason = "stopped"
        telemetry = None
        tec_warned = False
        stats = {}
        try:
            with rig.lock:
                lead = cfg.get("lead", 0.0)  # send the reference this far ahead: cancels the drive's tracking delay
                ff = cfg.get("ff", 0.0)  # + ff * acceleration: the second-order part of the inverse of the drive's lag (1/w0^2)
                dither, dither_w = cfg.get("dither", 0.0), 2 * math.pi * cfg.get("dither_hz", 0.0)  # a small fast wobble (output deg) to keep the drive out of its dead band
                targets = [rig.axis((r := reference(k * period / 1e6 + lead, cfg))[0] + ff * r[2] + dither * math.sin(dither_w * k * period / 1e6)) - rig.off[self.cid] for k in range(total)]
                br.stream_arm(self.cid, period, F5_MAX_SPEED)
                k = 0
                while k < min(total, lookahead):
                    _, took = br.stream_push(targets[k:k + 12])
                    k += took
                    if not took:
                        break
                if k >= total:
                    br.stream_end()
                if self.cancel.is_set():
                    raise InterruptedError
                board_t0 = br.stream_go()
                self.board_t0_us, self.reads = board_t0, 0
            t0 = time.monotonic() + 0.003  # the board starts 3 ms after W; sample times in the record are host time from here
            rec.emit({"kind": "stream_started", "board_t0_us": board_t0, "period_us": period, "ticks": total})
            with self.guard:
                self.first_sent = t0
            telemetry = threading.Thread(target=collect, args=(self, s, ticket, rec, t0), name="bench-feedback", daemon=True)
            telemetry.start()
            polled = 0.0
            while not self.cancel.is_set():
                if rec.error:
                    reason = f"recording failed: {rec.error}"
                    break
                now = time.monotonic()
                if now - t0 >= cfg["duration"] + 0.05:
                    reason = "completed"
                    break
                ahead = k - (now - t0) * 1e6 / period  # targets on the board not yet sent (an estimate: the ring is not polled)
                if k < total and ahead < lookahead:
                    free, took = br.stream_push(targets[k:k + 12])
                    for j in range(k, k + took):
                        self.targets.append({"t": j * period / 1e6, "angle": reference(j * period / 1e6, cfg)[0]})
                    k += took
                    if k >= total:
                        br.stream_end()
                    if took:
                        continue
                if now - polled > 0.5:
                    polled = now
                    stats = br.stream_stats()
                    self.board = stats
                    if (stats.get("tec_max") or 0) >= 96 and not tec_warned:  # error-passive is 128: the drive is close to going deaf (2026-11-14 dropout)
                        tec_warned = True
                        rec.emit({"kind": "bus_warning", "tec_max": stats["tec_max"], "elapsed_s": now - t0, "frames": br.recent_frames()})
                        rig.say(f"bus warning: TEC peak {stats['tec_max']} (128 = error-passive)")
                    if stats.get("tripped"):
                        reason = "stream stopped by the board: host fell behind (ring empty 100 ms)"
                        break
                self.cancel.wait(0.01)
            if self.telemetry_error:
                reason = self.telemetry_error
        except InterruptedError:
            pass
        except Exception as exc:
            reason = f"error: {exc}"
        finally:
            self.cancel.set()
            try:
                with rig.lock:
                    stats = br.stream_stop()
                    self.board = stats
                    rec.emit({"kind": "stream_stats", **stats})
                    rig.brake(s)
                    rig.synced[self.cid] = False
            except Exception as exc:
                reason += f"; stop failed: {exc}"
            if reason not in ("stopped", "completed"):  # keep what the bus looked like at the moment of the failure
                try:
                    rec.emit({"kind": "fault_snapshot", "reason": reason, "bus": br.bus_states(0.3), "frames": br.recent_frames()})
                except Exception as exc:
                    reason += f"; snapshot failed: {exc}"
            if telemetry is not None:
                telemetry.join(1)
                if telemetry.is_alive():
                    reason += "; feedback thread did not stop"
            try:
                rig.finish_record(rec, reason)
                if rec.error:
                    reason += f"; recording incomplete: {rec.error}"
            except Exception as exc:
                reason += f"; recording failed: {exc}"
            with self.guard:
                self.active, self.status = False, reason
            rig.lab.finish(ticket, "" if reason in ("stopped", "completed") else reason)
