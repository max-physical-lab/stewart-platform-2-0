"""bench 三頁控制台（同一個 server，`--http 8745`）：/fan 風扇 PWM、/imu 姿態、/motor 馬達點動。
走 CAN 橋（G474 bridge 或 ESP32 can-bridge）；風扇與 IMU 只有 G474 bridge 有。

    uv run python -m bench.jog [--port /dev/cu.usbmodemXXX] [--http 8745] [--ratio 16]

馬達角度一律是減速後的輸出軸（馬達 0x31 軸 ÷ ratio）。F5 的 speed 欄位使用手冊容許的最大值；
驅動器的運作模式仍有物理與韌體限制。bench 工具，不是 host/ 的控制路徑。
"""
from __future__ import annotations

import argparse
import atexit
import glob
import threading
import time
from http.server import ThreadingHTTPServer

from . import lab_drive
from . import lab_peripherals as peripherals
from . import lab_runs, lab_settings as settings
from host import owner

from .bridge import Bridge
from .lab_state import LabState
from .lab_connection import poll as poll_device, reconnect as reconnect_device
from .offline import OfflineBridge
from .lab_group import GroupRun
from .oscillation import Oscillation
from .jog_http import handler, serve
from .servo import AXIS_PER_REV, MODE_MAX_RPM, Servo

MODES = {0: "CR_OPEN", 1: "CR_CLOSE", 2: "CR_vFOC", 3: "SR_OPEN", 4: "SR_CLOSE", 5: "SR_vFOC"}


class Rig:
    """Two coordinate frames (servo42d-model §5): F5 targets are in the drive's internal frame, 0x31 reads another;
    clearing lag (F3 0->1, a target never reached) shifts one against the other, unreadably. So before a move the
    frames are synced: settled (|0x39| small), 0x92 makes them equal and zeroes 0x31, and the page's own zero (`off`,
    counts added to 0x31) absorbs the reset, so the angle shown does not jump."""

    SETTLED = 200  # |0x39| (51200 / motor turn): 1.4° of motor, 0.09° of output at 16:1

    def __init__(self, port: str, ratio: float):
        self.ratio = ratio
        self.port = port
        self.lock = threading.Lock()
        self.lab = LabState()
        try:
            if not port:
                raise ConnectionError("no unique USB serial device; connect one and use Reconnect")
            self.br = Bridge(port)
        except (OSError, ConnectionError) as exc:
            self.br = OfflineBridge(str(exc))
            self.lab.offline(str(exc))
        self.servos: dict[int, Servo] = {}
        self.state: dict[int, dict] = {}
        self.off: dict[int, int] = {}
        self.zero_source: dict[int, str] = {}
        self.synced: dict[int, bool] = {}
        self.command_hz, self.read_hz, self.lead_s = settings.COMMAND_HZ, settings.READ_HZ, settings.LEAD_MS / 1e3  # golden values (bench.limits / suite 2026-11-14)
        self.move_rpm, self.spin_rpm, self.spin_s = settings.MOVE_RPM, settings.SPIN_RPM, settings.SPIN_S  # shared by all drives, set from the page
        self.ff_s2 = settings.FF_MS2 / 1e6  # acceleration feed-forward, s^2
        self.dither_deg, self.dither_hz = 0.0, 0.0  # experimental: dead-band dither (output deg, Hz); off
        self.log: list[str] = []
        self.fan_pct: float | None = None  # the page value of the last `f` the bridge echoed
        self.fan_raw = False  # ...and whether it was raw duty (True) or mapped onto the fan's run window (False)
        self.tare: tuple[float, float] = (0.0, 0.0)  # the IMU page's zero (roll, pitch), this process only
        self.osc = Oscillation(self)
        self.group = GroupRun(self)
        self.buses: list[str] = []  # the bridge's S lines, refreshed by the idle poll

    def say(self, msg: str):
        self.log = (self.log + [time.strftime("%H:%M:%S ") + msg])[-12:]

    def deg(self, axis: int) -> float:
        return axis / AXIS_PER_REV * 360.0 / self.ratio

    def axis(self, deg: float) -> int:
        return round(deg / 360.0 * self.ratio * AXIS_PER_REV)

    def set_command_hz(self, value) -> str:
        return settings.apply(self, "command_hz", value)

    def set_read_hz(self, value) -> str:
        return settings.apply(self, "read_hz", value)

    def set_lead_ms(self, value) -> str:
        return settings.apply(self, "lead_ms", value)

    def scan(self):
        ticket = self.lab.begin("scan")
        if ticket is None:
            return "device busy: stop or wait before scanning"
        try:
            return self._scan(ticket)
        finally:
            self.lab.finish(ticket)

    def _scan(self, ticket):
        with self.lock:
            found = {}
            for cid in range(1, 7):
                if ticket.cancelled.is_set():
                    return "scan stopped"
                s = Servo(self.br, cid)
                if s.query(0x31, timeout=0.3, retries=1) is not None:  # > the bridge's 150 ms wait for an absent id
                    found[cid] = s
            offsets, origins = {}, {}
            for cid, s in list(found.items()):
                if ticket.cancelled.is_set():
                    return "scan stopped"
                if cid in self.off:
                    offsets[cid], origins[cid] = self.off[cid], self.zero_source[cid]
                else:
                    pos = s.pos()
                    if pos is None:
                        del found[cid]  # never fabricate a zero from a missing position
                        continue
                    offsets[cid], origins[cid] = -pos, "scan_current_position"
            self.servos = found
            self.state = {cid: {} for cid in found}
            self.off, self.zero_source = offsets, origins
            self.synced = {cid: False for cid in found}
            for cid, s in found.items():
                mode = s.cfg(0x82)
                self.state[cid]["mode"] = MODES.get(mode[-1], "?") if mode else None
                self.state[cid]["max_rpm"] = MODE_MAX_RPM.get(mode[-1]) if mode else None
                self.state[cid]["ma"] = lab_drive.settle_current(self, cid, s)
        self.say(f"scan: {sorted(found) or 'no drive answered'}")
        return "scanned"

    def poll(self):
        return poll_device(self)

    def reconnect(self):
        return reconnect_device(self)

    def begin_record(self, config):
        return lab_runs.begin(self, config)

    def finish_record(self, rec, status):
        lab_runs.finish(self, rec, status)

    def aux(self, fn):
        ticket = self.lab.begin("diagnostic")
        if ticket is None:
            return "device busy: stop or wait before this operation"
        try:
            return fn()
        finally:
            self.lab.finish(ticket)

    def sync(self, cid, drive, ticket=None):
        return lab_drive.sync(self, cid, drive, ticket)

    def clear_lag(self, cid, drive, ticket=None):
        return lab_drive.clear_lag(self, cid, drive, ticket)

    def brake(self, drive):
        return lab_drive.brake(self, drive)

    def act(self, cid: int, op: str, arg: float | None) -> str:
        if op == "stop":
            return self.stop_all()
        ticket = self.lab.begin("manual")
        if ticket is None:
            return "device busy: stop or wait before changing motor controls"
        try:
            return self._act(cid, op, arg, ticket)
        finally:
            self.lab.finish(ticket)

    def _act(self, cid, op, arg, ticket):
        s = self.servos.get(cid)
        if s is None:
            return f"ID{cid} not found"
        with self.lock:
            if ticket.cancelled.is_set():
                return "stopped"
            if op == "enable":
                if not self.clear_lag(cid, s, ticket):
                    return "stopped"
                return self.sync(cid, s, ticket) or f"ID{cid} enabled, holding here"
            if op == "release":
                if self.lab.dispatch(ticket, lambda: (s.send(0xF3, 0), True)[1]) is None:
                    return "stopped"
                self.synced[cid] = False
            elif op == "zero":  # the page's zero: no drive command
                p = s.pos()
                if p is None:
                    return f"ID{cid} no position reply"
                self.off[cid] = -p
                self.zero_source[cid] = "operator_current_position"
                return f"ID{cid} zero here"
            elif op == "vfoc":
                if self.lab.dispatch(ticket, lambda: (s.set_mode(5), True)[1]) is None:
                    return "stopped"
                self.state[cid]["mode"] = MODES[5]
                self.state[cid]["max_rpm"] = MODE_MAX_RPM[5]
            elif op == "current_save":  # 0x83 saved to the drive's flash: the value it powers up with
                ma = max(0, int(arg or 0))
                if not self.clear_lag(cid, s, ticket):
                    return "stopped"
                took = s.set_current(ma, save=True)
                self.state[cid]["ma"] = ma
                return f"ID{cid} current {ma} mA saved (first read {took:.1f} ms)"
            elif op == "current":  # 0x83 without saving: back to the flash value at the next power-up
                ma = max(0, int(arg or 0))
                if not self.clear_lag(cid, s, ticket):  # a target the weak current never reached would be chased the moment it rises
                    return "stopped"
                if self.lab.dispatch(ticket, lambda: (s.set_current(ma), True)[1]) is None:
                    return "stopped"
                self.state[cid]["ma"] = ma
                return f"ID{cid} current {ma} mA (not saved), holding here"
            elif op == "spin":
                return lab_drive.spin(self, cid, s, arg, ticket)
            elif op in ("goto", "jog"):
                if arg is None:
                    return "no angle"
                if not self.synced[cid] and (why := self.sync(cid, s, ticket)):
                    return why
                p = s.pos()
                if p is None:
                    return f"ID{cid} no position reply"
                if ticket.cancelled.is_set():
                    return "stopped"
                user = self.axis(arg) if op == "goto" else p + self.off[cid] + self.axis(arg)
                if self.lab.dispatch(ticket, lambda: (s.f5(user - self.off[cid], self.move_rpm, 0), True)[1]) is None:
                    return "stopped"
                return f"ID{cid} → {self.deg(user):.2f}°"
            else:
                return f"unknown op {op}"
        return f"ID{cid} {op}"

    def stop_all(self) -> str:
        """Brake every known drive, each on its own: one that cannot be reached does not leave the rest running."""
        self.lab.stop()
        failed: dict[int, str] = {}
        try:
            with self.lock:
                ids = list(self.servos)
                for cid, s in self.servos.items():
                    try:
                        self.brake(s)
                    except (OSError, ConnectionError) as exc:
                        failed[cid] = f"{type(exc).__name__}: {exc}"
                    self.synced[cid] = False
            if failed:
                self.lab.fault(f"stop could not be sent to {sorted(failed)}: {failed}")
        finally:
            self.lab.stopped()
        if failed:
            return f"stop sent to {len(ids) - len(failed)}/{len(ids)}; failed: {failed}"
        return f"stop sent to {ids} (not confirmed)" if ids else "no known drive: stop not sent"

    def imu(self):
        return peripherals.imu(self)

    def imu_tare(self, op):
        return peripherals.imu_tare(self, op)

    def fan(self, pct, raw=False):
        return peripherals.fan(self, pct, raw)

    def snapshot(self) -> dict:
        now = time.monotonic()
        with self.lock:
            motors = {cid: {**st, "zero_source": self.zero_source.get(cid),
                            "age_s": None if st.get("seen") is None else max(0.0, now - st["seen"])}
                      for cid, st in self.state.items()}
        return {"imu": self.imu(), "fan": self.fan_pct, "fan_raw": self.fan_raw, "ratio": self.ratio,
                "move_rpm": self.move_rpm, "spin_rpm": self.spin_rpm, "spin_s": self.spin_s, "command_hz": self.command_hz, "read_hz": self.read_hz, "lead_ms": self.lead_s * 1e3, "ff_ms2": self.ff_s2 * 1e6, "command_budget_hz": settings.FRAME_BUDGET_HZ, "motors": motors,
                "osc": self.osc.snapshot(), "group": self.group.snapshot(), "buses": self.buses, "lab": self.lab.snapshot(), "device": {"port": self.port, "error": self.br.error},
                "log": self.log, "max_rpm": {MODES[m]: v for m, v in MODE_MAX_RPM.items()}}



def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default=None, help="the bridge's serial port (default: the only /dev/cu.usbmodem*)")
    ap.add_argument("--http", type=int, default=8745)
    ap.add_argument("--ratio", type=float, default=16.0, help="gearbox reduction (motor turns per output turn)")
    a = ap.parse_args()
    port = a.port
    if port is None:
        ports = sorted(glob.glob("/dev/cu.usbmodem*"))
        port = ports[0] if len(ports) == 1 else ""
    if port:  # the G474 is the hub's while it holds it: reflash to the bridge image only after it is released (host/owner.py)
        owner.refuse_if_owned("bench.jog", "reflash to the bridge image only after it is released")
        owner.claim(port, "bench.jog")
        atexit.register(owner.release)
    rig = Rig(port, a.ratio)
    if rig.br.error is None:
        rig.scan()
    threading.Thread(target=rig.poll, daemon=True).start()
    print(f"bridge {port}; open http://127.0.0.1:{a.http}/")
    serve(rig, ThreadingHTTPServer(("127.0.0.1", a.http), handler(rig)))


if __name__ == "__main__":
    main()
