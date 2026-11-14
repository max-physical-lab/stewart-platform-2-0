"""bench 三頁控制台（同一個 server，`--http 8740`）：/fan 風扇 PWM、/imu 姿態、/motor 馬達點動。
走 CAN 橋（G474 bridge 或 ESP32 can-bridge）；風扇與 IMU 只有 G474 bridge 有。

    uv run python -m bench.jog [--port /dev/cu.usbmodemXXX] [--http 8740] [--ratio 16]

馬達角度一律是減速後的輸出軸（馬達 0x31 軸 ÷ ratio）。位置指令用 F5 acc=0：只有 acc=0 時實際轉速才被 speed 限住
（servo42d/05 實測：acc>0 落後時追趕可到 5000 RPM）。bench 工具，不是 host/ 的控制路徑。
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .bridge import Bridge
from .servo import AXIS_PER_REV, MODE_MAX_RPM, Servo

BENCH = Path(__file__).parent
ROUTES = {"/": "motor.html", "/motor": "motor.html", "/fan": "fan.html", "/imu": "imu.html",
          "/ui.css": "ui.css", "/ui.js": "ui.js"}
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript"}
MODES = {0: "CR_OPEN", 1: "CR_CLOSE", 2: "CR_vFOC", 3: "SR_OPEN", 4: "SR_CLOSE", 5: "SR_vFOC"}


class Rig:
    """Two coordinate frames (servo42d-model §5): F5 targets are in the drive's internal frame, 0x31 reads another;
    clearing lag (F3 0->1, a target never reached) shifts one against the other, unreadably. So before a move the
    frames are synced: settled (|0x39| small), 0x92 makes them equal and zeroes 0x31, and the page's own zero (`off`,
    counts added to 0x31) absorbs the reset, so the angle shown does not jump."""

    SETTLED = 200  # |0x39| (51200 / motor turn): 1.4° of motor, 0.09° of output at 16:1

    def __init__(self, port: str, ratio: float):
        self.br = Bridge(port)
        self.ratio = ratio
        self.lock = threading.Lock()
        self.servos: dict[int, Servo] = {}
        self.state: dict[int, dict] = {}
        self.off: dict[int, int] = {}
        self.synced: dict[int, bool] = {}
        self.rpm = 160  # 馬達 RPM（輸出 = ÷ ratio）
        self.log: list[str] = []
        self.fan_pct: int | None = None  # the duty the bridge echoed for its last `f`
        self.tare: tuple[float, float] = (0.0, 0.0)  # the IMU page's zero (roll, pitch), this process only

    def say(self, msg: str):
        self.log = (self.log + [time.strftime("%H:%M:%S ") + msg])[-12:]

    def deg(self, axis: int) -> float:
        return axis / AXIS_PER_REV * 360.0 / self.ratio

    def axis(self, deg: float) -> int:
        return round(deg / 360.0 * self.ratio * AXIS_PER_REV)

    def scan(self):
        with self.lock:
            found = {}
            for cid in range(1, 7):
                s = Servo(self.br, cid)
                if s.query(0x31, timeout=0.3, retries=1) is not None:  # > the bridge's 150 ms wait for an absent id
                    found[cid] = s
            self.servos = found
            self.state = {cid: {} for cid in found}
            # the page's zero lives in this process only, and 0x31 counts from the drive's last 0x92 / power-up: a first scan
            # makes where the shaft is the 0 (a rescan keeps the zero already set)
            self.off = {cid: self.off[cid] if cid in self.off else -(s.pos() or 0) for cid, s in found.items()}
            self.synced = {cid: False for cid in found}
            for cid, s in found.items():
                mode, cur = s.cfg(0x82), s.cfg(0x83)
                self.state[cid]["mode"] = MODES.get(mode[-1], "?") if mode else None
                self.state[cid]["max_rpm"] = MODE_MAX_RPM.get(mode[-1], 3000) if mode else 3000
                self.state[cid]["ma"] = int.from_bytes(cur[-2:], "big") if cur else None
        self.say(f"scan: {sorted(found) or 'no drive answered'}")

    def poll(self):
        while True:
            with self.lock:
                for cid, s in list(self.servos.items()):
                    p, en = s.pos(), s.enabled()
                    st = self.state[cid]
                    st["axis"] = p
                    st["deg"] = None if p is None else self.deg(p + self.off[cid])
                    st["enabled"] = en
                    st["synced"] = self.synced[cid]
                    st["ok"] = p is not None
            time.sleep(0.1)

    def sync(self, cid: int, s: Servo) -> str | None:
        """Make the motion frame equal to the reading frame here; None, or why not."""
        v, e = s.rpm(), s.err()  # 0x39 alone is small while a speed-limited F5 is still moving: 0x92 is refused then
        if v is None or abs(v) > 2:  # after F7 it reads ±1 for seconds while creeping 0.01°/s of output; 0x92 has the last word
            return f"ID{cid} still moving ({v} RPM): wait, or Stop"
        if e is None or abs(e) > self.SETTLED:
            return f"ID{cid} not settled (0x39 = {e}): press Enable to clear the lag"
        p = s.pos()
        r = s.send(0x92)
        if p is None or not r or r[1] != 1:
            return f"ID{cid} sync failed (0x31 {p}, 0x92 {r and r.hex()})"
        self.off[cid] += p
        self.synced[cid] = True
        return None

    def clear_lag(self, cid: int, s: Servo):
        """F3 0 -> 1: the drive's target becomes where it is (it holds here); the frames drift apart, so unsynced."""
        s.send(0xF3, 0)
        time.sleep(0.05)
        s.send(0xF3, 1)
        time.sleep(0.15)
        self.synced[cid] = False

    def brake(self, s: Servo):
        """F7: brakes in ~0.1 s and stays enabled. Sent unpaced (T): this drive never answers it (2026-11-07, G474
        bridge, moving or at rest), and a Q would hold the bus 150 ms for nothing."""
        s.br.send(s.id, s.frame(0xF7), "F7", expect=False)

    def act(self, cid: int, op: str, arg: float | None) -> str:
        s = self.servos.get(cid)
        if s is None:
            return f"ID{cid} not found"
        with self.lock:
            if op == "enable":
                self.clear_lag(cid, s)
                return self.sync(cid, s) or f"ID{cid} enabled, holding here"
            if op == "release":
                s.send(0xF3, 0)
                self.synced[cid] = False
            elif op == "zero":  # the page's zero: no drive command
                p = s.pos()
                if p is None:
                    return f"ID{cid} no position reply"
                self.off[cid] = -p
                return f"ID{cid} zero here"
            elif op == "stop":
                self.brake(s)
                self.synced[cid] = False
                time.sleep(0.2)
                return f"ID{cid} stop sent, {s.rpm()} RPM"
            elif op == "vfoc":
                s.set_mode(5)
                self.state[cid]["mode"] = MODES[5]
                self.state[cid]["max_rpm"] = MODE_MAX_RPM[5]
            elif op == "current":  # 0x83 without saving: back to the flash value at the next power-up
                ma = max(0, min(int(arg or 0), 3000))
                self.clear_lag(cid, s)  # a target the weak current never reached would be chased the moment it rises
                s.set_current(ma)
                self.state[cid]["ma"] = ma
                return f"ID{cid} current {ma} mA (not saved), holding here"
            elif op in ("goto", "jog"):
                if arg is None:
                    return "no angle"
                if not self.synced[cid] and (why := self.sync(cid, s)):
                    return why
                p = s.pos()
                if p is None:
                    return f"ID{cid} no position reply"
                user = self.axis(arg) if op == "goto" else p + self.off[cid] + self.axis(arg)
                s.f5(user - self.off[cid], self.rpm, 0)
                return f"ID{cid} → {self.deg(user):.2f}°"
            else:
                return f"unknown op {op}"
        return f"ID{cid} {op}"

    def stop_all(self) -> str:
        with self.lock:
            for cid, s in self.servos.items():
                self.brake(s)
                self.synced[cid] = False
        return "STOP all"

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

    def snapshot(self) -> dict:
        return {"imu": self.imu(), "fan": self.fan_pct, "ratio": self.ratio, "rpm": self.rpm, "motors": self.state,
                "log": self.log, "max_rpm": {MODES[m]: v for m, v in MODE_MAX_RPM.items()}}


def handler(rig: Rig):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def reply(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            name = ROUTES.get(self.path)
            if name:
                self.reply(200, (BENCH / name).read_bytes(), TYPES[Path(name).suffix])
            elif self.path == "/api/state":
                self.reply(200, json.dumps(rig.snapshot()).encode(), "application/json")
            else:
                self.reply(404, b"", "text/plain")

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            op = req.get("op", "")
            if op == "scan":
                rig.scan()
                msg = "scanned"
            elif op == "bus":  # the bridge's S lines: each bus's state and error counters
                msg = " | ".join(rig.br.bus_states()) or "bus: no S reply from the bridge"
            elif op == "fan":
                msg = rig.fan(int(float(req.get("arg", 0))))
            elif op in ("imu_zero", "imu_reset"):
                msg = rig.imu_tare(op)
            elif op == "stop_all":
                msg = rig.stop_all()
            elif op == "rpm":
                # no cap of ours: the drive's own limit for its working mode (0x82; manual 02: OPEN 400, CLOSE 1500, vFOC 3000)
                hw = min((m.get("max_rpm", 3000) for m in rig.state.values()), default=3000)
                want = int(req.get("arg", 160))
                rig.rpm = max(1, min(want, hw))
                msg = f"speed {rig.rpm} motor RPM = {rig.rpm / rig.ratio:.1f} output RPM" + (f" (drive limit {hw}, asked {want})" if want > hw else "")
            else:
                arg = req.get("arg")
                try:
                    msg = rig.act(int(req.get("id", 0)), op, None if arg is None else float(arg))
                except (RuntimeError, ConnectionError) as e:  # a write the drive did not take (set_mode's read-back)
                    msg = f"ID{req.get('id')} {op} failed: {e}"
            rig.say(msg)
            self.reply(200, json.dumps({"msg": msg}).encode(), "application/json")

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default=None, help="the bridge's serial port (default: the only /dev/cu.usbmodem*)")
    ap.add_argument("--http", type=int, default=8740)
    ap.add_argument("--ratio", type=float, default=16.0, help="gearbox reduction (motor turns per output turn)")
    a = ap.parse_args()
    port = a.port
    if port is None:
        ports = sorted(glob.glob("/dev/cu.usbmodem*"))
        if len(ports) != 1:
            raise SystemExit(f"--port needed: found {ports or 'no /dev/cu.usbmodem*'}")
        port = ports[0]
    rig = Rig(port, a.ratio)
    rig.scan()
    threading.Thread(target=rig.poll, daemon=True).start()
    print(f"bridge {port}; open http://127.0.0.1:{a.http}/")
    ThreadingHTTPServer(("127.0.0.1", a.http), handler(rig)).serve_forever()


if __name__ == "__main__":
    main()
