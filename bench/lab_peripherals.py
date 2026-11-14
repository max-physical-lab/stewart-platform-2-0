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

def fan(self, pct: int) -> str:
    """`f <pct>` to the bridge: the fan's PWM duty on PC7 (the MOSFET inverts it, the gate gets 100-pct).
    The bridge echoes `PWM <pct>%`; no echo means it did not take the line."""
    pct = max(0, min(100, pct))
    with self.lock:
        self.br.pwm_ack = None
        self.br.raw(f"f {pct}")
        end = time.monotonic() + 0.5
        while self.br.pwm_ack != pct and time.monotonic() < end:
            time.sleep(0.01)
    if self.br.pwm_ack != pct:
        return "fan: no echo from the bridge (G474 bridge with the fan line?)"
    self.fan_pct = pct
    return f"fan {pct}% (gate {100 - pct}%, MOSFET inverts)"

