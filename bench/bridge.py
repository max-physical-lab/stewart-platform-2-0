"""USB-CDC 端：跟 firmware/can-bridge 對話。只懂幀與時間戳，不懂馬達協議。

所有時間都用 ESP32 的 esp_timer 微秒（板上時鐘），host 時鐘只拿來做逾時。
"""
from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

import serial

from .bridge_stream import StreamMixin


@dataclass
class Capture:
    """一段測試期間的完整原始紀錄：收到的每一幀、送出的每一幀（含板上送出時間）。"""
    frames: list[tuple[int, int, str]] = field(default_factory=list)   # (t_us, id, hex)
    sends: list[tuple[int, str, str]] = field(default_factory=list)    # (t_us, hex, label)
    timeouts: list[int] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    imu: list[tuple[int, int, int, int, int, int, int]] = field(default_factory=list)  # (t_us, ax, ay, az, gx, gy, gz) raw
    sink: Callable[[dict], bool] | None = field(default=None, repr=False)
    f5_count: int = 0
    f5_first_us: int | None = None
    f5_last_us: int | None = None

    def emit(self, event: dict):
        if self.sink is not None:
            self.sink(event)


class Bridge(StreamMixin):
    def __init__(self, port: str):
        # Same cooperative OS lock as the formal real-machine transport. Other programs must also request it.
        self.ser = serial.Serial(port, 115200, timeout=0.05, write_timeout=0.25, exclusive=True)
        time.sleep(0.3)
        self.ser.reset_input_buffer()
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._write_lock = threading.RLock()
        self._stream_query_lock = threading.Lock()
        self._stream_querying = False
        self._pending: list[tuple[str, str]] = []   # 等 K 的 (hex, label)，FIFO
        self._recent: deque[tuple[int, int, int, bytes]] = deque(maxlen=256)  # (seq, t, id, data)
        self._frame_seq = 0
        self._status: str | None = None
        self._s_lines: list[str] = []  # every S line of the last bus_states() call (one per CAN bus)
        self.imu: tuple[int, ...] | None = None  # the latest M line of a G474 bridge with an IMU: (t_us, ax..gz raw counts)
        self.imu_who: str | None = None
        self.imu_seen = 0.0
        self.pwm_ack: int | None = None  # the G474 bridge's `PWM <per-mille>` echo of its last `f <n>` (fan power duty on PC7)
        self.stream_rx: dict[str, list[str]] = {}  # the board-timed stream's replies (AS/B/W/Z/Y/Y2/YH), latest line each
        self.cap: Capture | None = None
        self.last_k_us = 0
        self.error: str | None = None
        self.tainted = False  # a timed-out query may still produce an unidentifiable late reply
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
            try:
                chunk = self.ser.read(max(1, self.ser.in_waiting))
            except (OSError, serial.SerialException) as exc:
                with self._cond:
                    self.error = f"serial read failed: {exc}"
                    self._alive = False
                    self._cond.notify_all()
                return
            if not chunk:
                continue
            buf += chunk
            *lines, buf = buf.split(b"\n")
            with self._cond:
                try:
                    for raw in lines:
                        self._handle(raw.decode(errors="replace").strip())
                except (ValueError, IndexError) as exc:
                    self.error = f"invalid bridge line: {exc}"
                    self._alive = False
                    self._cond.notify_all()
                    return
                self._cond.notify_all()

    def _handle(self, line: str):
        if not line:
            return
        tag, *rest = line.split()
        cap = self.cap
        if cap:
            event = {"kind": "bridge_line", "host_receive_monotonic_ns": time.monotonic_ns(), "line": line}
            # F/X and numerical K carry the G474 clock. K is enqueue, not a CAN transmission timestamp.
            if tag == "F" and rest and rest[-1].isdigit():
                event["board_us"] = int(rest[-1])
            elif tag in ("K", "X") and rest and rest[0].isdigit():
                event["board_us"] = int(rest[0])
            cap.emit(event)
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
                if label == "F5":
                    cap.f5_count += 1
                    if cap.f5_first_us is None:
                        cap.f5_first_us = t
                    cap.f5_last_us = t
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
        elif tag == "PWM" and rest:  # G474 bridge: PWM <per-mille>  (echo of `f <n>`)
            self.pwm_ack = int(rest[0].rstrip("%"))
        elif tag == "YW" and len(rest) == 8:  # YW b<bus> n sum(hi lo) sum2(hi lo) min max: SOF-to-SOF intervals, 2 us ticks
            self.stream_rx["YW" + rest[0]] = rest[1:]
        elif tag in ("AS", "B", "W", "Z", "Y", "Y2", "YH", "YE"):  # G474 bridge stream.c replies
            self.stream_rx[tag] = rest
        elif tag in ("E", "A"):  # A <alerts> <t_us>：bus error 等告警，帶板上時戳
            if cap:
                cap.errors.append(line)

    # ---------- commands ----------
    def send(self, cid: int, data: bytes, label: str = "", expect: bool = False):
        """expect=True → 韌體 Q：送出後等該 id 回覆才放行下一幀（會回覆的指令一律如此，避免同 ID 撞幀）。"""
        with self._write_lock:
            with self._cond:
                self._pending.append((data.hex(), label))
                if self.cap:
                    self.cap.emit({"kind": "host_submit", "host_monotonic_ns": time.monotonic_ns(), "id": cid,
                                   "data": data.hex(), "label": label, "expect_reply": expect})
            self.ser.write(f"{'Q' if expect else 'T'} {cid:x} {data.hex()}\n".encode())

    def raw(self, line: str):
        """A text line for the G474 bridge's own commands (`f <pct>`, `g`, `o`…), not a CAN frame."""
        with self._write_lock:
            self.ser.write((line + "\n").encode())

    def try_stream(self, cid: int, data: bytes, label: str) -> bool:
        """A latest target is skipped, not queued, while a read or earlier host submission is outstanding."""
        with self._write_lock:
            with self._cond:
                if self.error or self._stream_querying or self._pending:
                    return False
            self.send(cid, data, label, expect=False)
            return True

    def stream_query(self, cid: int, data: bytes, code: int, cancelled: threading.Event):
        """One read at a time; do not queue targets behind a pending bridge reply."""
        with self._stream_query_lock:
            with self._write_lock, self._cond:
                self._stream_querying = True
            try:
                deadline = time.monotonic() + 0.05
                with self._cond:
                    while self._pending and not cancelled.is_set() and not self.error and time.monotonic() < deadline:
                        self._cond.wait(0.005)
                    if self._pending or cancelled.is_set() or self.error:
                        return None
                # The bridge gives an unanswered Q 150 ms before it drains; do not start another read earlier.
                reply = self.query(cid, data, code, timeout=0.16, label=f"sample:{code:02x}")
                if reply is None:
                    self.tainted = True
                return reply
            finally:
                with self._cond:
                    self._stream_querying = False
                    self._cond.notify_all()

    def wait_sent(self, timeout: float = 0.1) -> int:
        """等所有已送出的 T 都拿到板上時間戳，回傳最後一個。"""
        end = time.monotonic() + timeout
        with self._cond:
            while self._pending and time.monotonic() < end:
                self._cond.wait(0.01)
            return self.last_k_us

    def query(self, cid: int, data: bytes, code: int, timeout: float = 0.05,
              label: str | None = None) -> tuple[int, bytes] | None:
        """送一幀（Q）並等回覆（首位元組 == code）。輪詢中也安全：韌體把它排進 ping-pong。
        只收送出後才到的幀；但同碼的寫入 ack 與讀取回覆無法區分，所以寫入也必須走 query 把自己的 ack 吃掉。"""
        with self._cond:
            seq0 = self._frame_seq
        self.send(cid, data, label or f"q{code:02x}", expect=True)
        end = time.monotonic() + timeout
        with self._cond:
            while time.monotonic() < end:
                if self.error:
                    raise ConnectionError(self.error)
                for seq, t, fid, fd in self._recent:
                    if seq > seq0 and fid == cid and fd[:1] == bytes([code]):
                        return t, fd
                self._cond.wait(0.005)
        return None

    def recent_frames(self, n: int = 64) -> list[list]:
        """The last n received frames as [board_us, id, hex]: what the bus said just before something went wrong."""
        with self._cond:
            return [[t, cid, d.hex()] for _, t, cid, d in list(self._recent)[-n:]]

    def frames_after(self, seq: int, timeout: float = 0.02) -> tuple[list[tuple[int, int, bytes]], int]:
        """Every received frame (board time, id, data) after frame number `seq`, and the new number; waits up to `timeout` for the first."""
        with self._cond:
            if self.error:
                raise ConnectionError(self.error)
            if self._frame_seq == seq:
                self._cond.wait(timeout)
            return [(t, fid, fd) for s, t, fid, fd in self._recent if s > seq], self._frame_seq

    def frame_seq(self) -> int:
        with self._cond:
            return self._frame_seq

    def frames_since(self, seq: int, cid: int, code: int, timeout: float = 0.02) -> tuple[list[tuple[int, bytes]], int]:
        """Replies (board time, data) with first byte `code` from `cid` that arrived after frame number `seq`; waits up to `timeout`."""
        end = time.monotonic() + timeout
        with self._cond:
            while True:
                if self.error:
                    raise ConnectionError(self.error)
                got = [(t, fd) for s, t, fid, fd in self._recent if s > seq and fid == cid and fd[:1] == bytes([code])]
                if got or time.monotonic() >= end:
                    return got, self._frame_seq
                self._cond.wait(max(0.0, end - time.monotonic()))

    def poll(self, cid: int, data: bytes, period_us: int, n: int):
        self.ser.write(f"P {cid:x} {data.hex()} {period_us} {n}\n".encode())

    def poll_stop(self, cid: int, data: bytes):
        self.poll(cid, data, 0, 0)
        time.sleep(0.02)

    def status(self, timeout: float = 0.2) -> str | None:
        with self._cond:
            self._status = None
        self.ser.write(b"S\n")
        end = time.monotonic() + timeout
        with self._cond:
            while self._status is None and time.monotonic() < end:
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

    def capture(self, sink: Callable[[dict], bool] | None = None) -> Capture:
        with self._cond:
            if self.cap is not None:
                raise RuntimeError("capture already active")
            self.cap = Capture(sink=sink)
            return self.cap

    def end_capture(self) -> Capture:
        with self._cond:
            cap, self.cap = self.cap, None
        if cap is None:
            raise RuntimeError("end_capture without capture")
        return cap
