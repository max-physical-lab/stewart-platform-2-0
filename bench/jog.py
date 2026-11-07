"""極簡馬達點動頁：讀角度、指定角度、點動、歸零、致能／釋放、急停。走 CAN 橋（G474 bridge 或 ESP32 can-bridge）。

    uv run python -m bench.jog [--port /dev/cu.usbmodemXXX] [--http 8740] [--ratio 16]

角度一律是減速後的輸出軸（馬達 0x31 軸 ÷ ratio）。位置指令用 F5 acc=0：只有 acc=0 時實際轉速才被 speed 限住
（servo42d/05 實測：acc>0 落後時追趕可到 5000 RPM）。bench 工具，不是 host/ 的控制路徑。
"""
from __future__ import annotations

import argparse
import glob
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .bridge import Bridge
from .servo import AXIS_PER_REV, MODE_MAX_RPM, Servo

PAGE = Path(__file__).with_name("jog.html")
MODES = {0: "CR_OPEN", 1: "CR_CLOSE", 2: "CR_vFOC", 3: "SR_OPEN", 4: "SR_CLOSE", 5: "SR_vFOC"}


class Rig:
    def __init__(self, port: str, ratio: float):
        self.br = Bridge(port)
        self.ratio = ratio
        self.lock = threading.Lock()
        self.servos: dict[int, Servo] = {}
        self.state: dict[int, dict] = {}
        self.rpm = 160  # 馬達 RPM（輸出 = ÷ ratio）
        self.log: list[str] = []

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
            for cid, s in found.items():
                mode, cur = s.cfg(0x82), s.cfg(0x83)
                self.state[cid]["mode"] = MODES.get(mode[-1], "?") if mode else None
                self.state[cid]["ma"] = int.from_bytes(cur[-2:], "big") if cur else None
        self.say(f"scan: {sorted(found) or 'no drive answered'}")

    def poll(self):
        while True:
            with self.lock:
                for cid, s in list(self.servos.items()):
                    p, en = s.pos(), s.enabled()
                    st = self.state[cid]
                    st["axis"] = p
                    st["deg"] = None if p is None else self.deg(p)
                    st["enabled"] = en
                    st["ok"] = p is not None
            time.sleep(0.1)

    def act(self, cid: int, op: str, arg: float | None) -> str:
        s = self.servos.get(cid)
        if s is None:
            return f"ID{cid} not found"
        with self.lock:
            if op == "enable":
                s.send(0xF3, 1)
            elif op == "release":
                s.send(0xF3, 0)
            elif op == "zero":
                r = s.send(0x92)
                return f"ID{cid} zero {'ok' if r and r[1] == 1 else 'failed'}"
            elif op == "stop":
                r = s.send(0xF7)
                return f"ID{cid} stop {'ok' if r and r[1] == 1 else 'no reply'}"
            elif op == "vfoc":
                s.set_mode(5)
                self.state[cid]["mode"] = MODES[5]
            elif op == "current":  # 0x83 without saving: back to the flash value at the next power-up
                ma = max(0, min(int(arg or 0), 3000))
                p = s.pos()  # an F5 target the weak current never reached would be chased the moment it rises: hold here first
                if p is None:
                    return f"ID{cid} no position reply"
                s.f5(p, self.rpm, 0)
                s.set_current(ma)
                self.state[cid]["ma"] = ma
                return f"ID{cid} current {ma} mA (not saved)"
            elif op in ("goto", "jog"):
                if arg is None:
                    return "no angle"
                p = s.pos()
                if p is None:
                    return f"ID{cid} no position reply"
                target = self.axis(arg) if op == "goto" else p + self.axis(arg)
                s.f5(target, self.rpm, 0)
                return f"ID{cid} → {self.deg(target):.2f}°"
            else:
                return f"unknown op {op}"
        return f"ID{cid} {op}"

    def stop_all(self) -> str:
        with self.lock:
            for s in self.servos.values():
                s.send(0xF7)
        return "STOP all"

    def snapshot(self) -> dict:
        return {"ratio": self.ratio, "rpm": self.rpm, "motors": self.state, "log": self.log,
                "max_rpm": {MODES[m]: v for m, v in MODE_MAX_RPM.items()}}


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
            if self.path == "/":
                self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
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
            elif op == "stop_all":
                msg = rig.stop_all()
            elif op == "rpm":
                rig.rpm = max(1, min(int(req.get("arg", 160)), 1500))
                msg = f"speed {rig.rpm} motor RPM = {rig.rpm / rig.ratio:.1f} output RPM"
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
