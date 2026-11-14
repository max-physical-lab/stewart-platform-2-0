"""USB-CDC 端：跟 firmware/can-bridge 對話。只懂幀與時間戳，不懂馬達協議。

所有時間都用 ESP32 的 esp_timer 微秒（板上時鐘），host 時鐘只拿來做逾時。
"""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field

import serial


@dataclass
class Capture:
    """一段測試期間的完整原始紀錄：收到的每一幀、送出的每一幀（含板上送出時間）。"""
    frames: list[tuple[int, int, str]] = field(default_factory=list)   # (t_us, id, hex)
    sends: list[tuple[int, str, str]] = field(default_factory=list)    # (t_us, hex, label)
    timeouts: list[int] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    imu: list[tuple[int, int, int, int, int, int, int]] = field(default_factory=list)  # (t_us, ax, ay, az, gx, gy, gz) raw


class Bridge:
    def __init__(self, port: str):
        self.ser = serial.Serial(port, 115200, timeout=0.05)
        time.sleep(0.3)
        self.ser.reset_input_buffer()
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._pending: list[tuple[str, str]] = []   # 等 K 的 (hex, label)，FIFO
        self._recent: deque[tuple[int, int, int, bytes]] = deque(maxlen=256)  # (seq, t, id, data)
        self._frame_seq = 0
        self._status: str | None = None
        self._s_lines: list[str] = []  # every S line of the last bus_states() call (one per CAN bus)
        self.imu: tuple[int, ...] | None = None  # the latest M line of a G474 bridge with an IMU: (t_us, ax..gz raw counts)
        self.imu_who: str | None = None
        self.imu_seen = 0.0
        self.pwm_ack: int | None = None  # the G474 bridge's `PWM <n>%` echo of its last `f <n>` (fan duty on PC7)
        self.cap: Capture | None = None
        self.last_k_us = 0
        self._alive = True
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def close(self):
        self._alive = False
        self._thread.join(timeout=1)
        self.ser.close()

    # ---------- reader ----------
    def _reader(self):
        buf = b""
        while self._alive:
            # read(n) 會等滿 n bytes 或逾時 → 行會被成批延遲 50 ms；只讀已到的
            chunk = self.ser.read(max(1, self.ser.in_waiting))
            if not chunk:
                continue
            buf += chunk
            *lines, buf = buf.split(b"\n")
            with self._cond:
                for raw in lines:
                    self._handle(raw.decode(errors="replace").strip())
                self._cond.notify_all()

    def _handle(self, line: str):
        if not line:
            return
        tag, *rest = line.split()
        cap = self.cap
        if tag == "F":
            cid, hx, t = int(rest[0], 16), rest[1] if len(rest) > 2 else "", int(rest[-1])
            self._frame_seq += 1
            self._recent.append((self._frame_seq, t, cid, bytes.fromhex(hx)))
            if cap:
                cap.frames.append((t, cid, hx))
        elif tag == "K" and rest and rest[0].lstrip("-").isdigit():
            t = int(rest[0])
            self.last_k_us = t
            echo = rest[1].lower() if len(rest) > 1 else ""
            # 依回顯內容配對；中間沒配到的是被韌體丟掉的幀（E tx queue full 等）
            i = next((k for k, (hx, _) in enumerate(self._pending) if hx == echo), None)
            if i is None:
                hx, label = echo or "?", "?"
            else:
                dropped, self._pending = self._pending[:i], self._pending[i:]
                hx, label = self._pending.pop(0)
                if cap:
                    cap.errors += [f"dropped {h} {lb}" for h, lb in dropped]
            if cap:
                cap.sends.append((t, hx, label))
        elif tag == "X":
            if cap:
                cap.timeouts.append(int(rest[0]))
        elif tag == "S":
            self._status = line
            self._s_lines.append(line)
        elif tag == "M" and len(rest) == 7:  # G474 bridge IMU: M <t_us> ax ay az gx gy gz
            self.imu = tuple(int(x) for x in rest)
            self.imu_seen = time.monotonic()
            if cap:
                cap.imu.append(self.imu)  # type: ignore[arg-type]
        elif tag == "I" and rest:
            self.imu_who = rest[0]
        elif tag == "PWM" and rest:  # G474 bridge: PWM <n>%  (echo of `f <n>`)
            self.pwm_ack = int(rest[0].rstrip("%"))
        elif tag in ("E", "A"):  # A <alerts> <t_us>：bus error 等告警，帶板上時戳
            if cap:
                cap.errors.append(line)

    # ---------- commands ----------
    def send(self, cid: int, data: bytes, label: str = "", expect: bool = False):
        """expect=True → 韌體 Q：送出後等該 id 回覆才放行下一幀（會回覆的指令一律如此，避免同 ID 撞幀）。"""
        with self._cond:
            self._pending.append((data.hex(), label))
        self.ser.write(f"{'Q' if expect else 'T'} {cid:x} {data.hex()}\n".encode())

    def raw(self, line: str):
        """A text line for the G474 bridge's own commands (`f <pct>`, `g`, `o`…), not a CAN frame."""
        self.ser.write((line + "\n").encode())

    def wait_sent(self, timeout: float = 0.1) -> int:
        """等所有已送出的 T 都拿到板上時間戳，回傳最後一個。"""
        end = time.time() + timeout
        with self._cond:
            while self._pending and time.time() < end:
                self._cond.wait(0.01)
            return self.last_k_us

    def query(self, cid: int, data: bytes, code: int, timeout: float = 0.05,
              label: str | None = None) -> tuple[int, bytes] | None:
        """送一幀（Q）並等回覆（首位元組 == code）。輪詢中也安全：韌體把它排進 ping-pong。
        只收送出後才到的幀；但同碼的寫入 ack 與讀取回覆無法區分，所以寫入也必須走 query 把自己的 ack 吃掉。"""
        with self._cond:
            seq0 = self._frame_seq
        self.send(cid, data, label or f"q{code:02x}", expect=True)
        end = time.time() + timeout
        with self._cond:
            while time.time() < end:
                for seq, t, fid, fd in self._recent:
                    if seq > seq0 and fid == cid and fd[:1] == bytes([code]):
                        return t, fd
                self._cond.wait(0.005)
        return None

    def poll(self, cid: int, data: bytes, period_us: int, n: int):
        self.ser.write(f"P {cid:x} {data.hex()} {period_us} {n}\n".encode())

    def poll_stop(self, cid: int, data: bytes):
        self.poll(cid, data, 0, 0)
        time.sleep(0.02)

    def status(self, timeout: float = 0.2) -> str | None:
        with self._cond:
            self._status = None
        self.ser.write(b"S\n")
        end = time.time() + timeout
        with self._cond:
            while self._status is None and time.time() < end:
                self._cond.wait(0.01)
            return self._status

    def bus_states(self, timeout: float = 0.3) -> list[str]:
        """`S` → one line per CAN bus (state, TEC, REC), in bus order."""
        with self._cond:
            self._s_lines = []
        self.ser.write(b"S\n")
        time.sleep(timeout)
        with self._cond:
            return list(self._s_lines)

    def capture(self) -> Capture:
        with self._cond:
            self.cap = Capture()
            return self.cap

    def end_capture(self) -> Capture:
        with self._cond:
            cap, self.cap = self.cap, None
        if cap is None:
            raise RuntimeError("end_capture without capture")
        return cap
