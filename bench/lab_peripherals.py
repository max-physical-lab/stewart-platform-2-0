"""The existing fan and IMU functions, shared by the bench console."""
import math
import time


def imu(self) -> dict | None:
    """Tilt from the accelerometer (+-4 g, 8192/g) and rates (+-500 dps, 65.5/dps), sensor frame, minus the zero;
    None until it speaks."""
    m = self.br.imu
    if m is None or time.monotonic() - self.br.imu_seen > 0.5:
        return None
    _, ax, ay, az, gx, gy, gz = m
    roll, pitch = math.degrees(math.atan2(ay, az)), math.degrees(math.atan2(-ax, math.hypot(ay, az)))
    return {"roll": roll - self.tare[0], "pitch": pitch - self.tare[1],
            "g": math.sqrt(ax * ax + ay * ay + az * az) / 8192.0, "rate": [gx / 65.5, gy / 65.5, gz / 65.5]}

def imu_tare(self, op: str) -> str:
    if op == "imu_reset":
        self.tare = (0.0, 0.0)
        return "IMU zero cleared"
    m = self.imu()
    if m is None:
        return "IMU not answering: nothing to zero"
    self.tare = (self.tare[0] + m["roll"], self.tare[1] + m["pitch"])
    return "IMU zeroed here"

# The fan's measured window (operator, 2026-11-14, power wires only on the LR7843): the lowest duty that keeps it running
# is 11 %, it saturates near 18 %, and below ~15 % it only holds a speed if it was first spun above that.
FAN_MIN_PM, FAN_MAX_PM, FAN_KICK_PM, FAN_KICK_S = 110, 180, 160, 1.0  # per-mille of the 25 kHz period; kick: 16 % for 1 s


def fan(self, pct: float, raw: bool = False) -> str:
    """The page's duty -> the bridge's `f <per-mille>`. Mapped mode (default): 0 is off, 1-100 map linearly onto 11-18 %
    duty, and from off to a target under the kick level the fan is first driven at the kick duty. Raw mode: the value is
    the duty in percent, 0.1 steps, no mapping, no kick. The bridge echoes `PWM <per-mille>`."""
    pct = max(0.0, min(100.0, float(pct)))
    if raw:
        pm = round(pct * 10)
    else:
        pct = round(pct)
        pm = 0 if pct == 0 else round(FAN_MIN_PM + (FAN_MAX_PM - FAN_MIN_PM) * pct / 100)
    with self.lock:
        if not raw and (self.fan_pct or 0) == 0 and 0 < pm < FAN_KICK_PM:
            if (why := _fan_send(self, FAN_KICK_PM)):
                return why
            time.sleep(FAN_KICK_S)
        if (why := _fan_send(self, pm)):
            return why
    self.fan_pct, self.fan_raw = pct, raw
    return f"fan {pct:g}% ({'raw' if raw else 'mapped'}, duty {pm / 10:.1f}%)"


def _fan_send(self, pm: int) -> str | None:
    self.br.pwm_ack = None
    self.br.raw(f"f {pm}")
    end = time.monotonic() + 0.5
    while self.br.pwm_ack != pm and time.monotonic() < end:
        time.sleep(0.01)
    return None if self.br.pwm_ack == pm else "fan: no echo from the bridge (G474 bridge with the fan line?)"
