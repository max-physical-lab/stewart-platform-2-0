"""SERVO42D CAN 協議（手冊 V1.0.9，見 docs/hardware/servo42d/）。

座標慣例：axis = 0x31 累積編碼器，16384/圈，CW 為正。
所有寫入型設定都以 0x00 讀回驗證，不信任回覆（no-ack 下設定類可能不回）。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .bridge import Bridge

AXIS_PER_REV = 0x4000
F5_MAX_SPEED = 3000  # highest F5 speed value documented by the drive; no unlimited value is defined
MODE_MAX_RPM = {3: 400, 4: 1500, 5: 3000}
# 0x00 可讀回的設定碼（實測 2026-10-17 全部有回覆）
CONFIG_CODES = [0x82, 0x83, 0x9B, 0x84, 0x85, 0x86, 0x87, 0x88, 0x89, 0x8A, 0x8B,
                0x8C, 0x8F, 0x95, 0x9D, 0x98, 0x90, 0x94, 0x9A, 0x9E]


def i24(v: int) -> bytes:
    return (v & 0xFFFFFF).to_bytes(3, "big")


def signed(b: bytes) -> int:
    return int.from_bytes(b, "big", signed=True)


class Servo:
    def __init__(self, br: Bridge, cid: int):
        self.br, self.id = br, cid

    def frame(self, *payload: int) -> bytes:
        body = bytes(payload)
        return body + bytes([(self.id + sum(body)) & 0xFF])

    # 0x8C no-ack 只靜音運動指令；其餘（設定、F3、F7、0x92、讀取）都會回覆 → 走 Q（實測 2026-10-17）
    SILENT = {0xF4, 0xF5, 0xF6, 0xFD, 0xFE}

    def send(self, *payload: int, label: str = "") -> bytes | None:
        """運動指令：送出即返回。其餘（設定、F3、0x3D、0x92…）：等並吃掉自己的 ack 再返回——
        ack 晚到時（保護觸發中實測 >5 ms）否則會被下一個同碼讀取誤認成讀回值。0x3D 解除不回覆，白等 50 ms 無害。"""
        lbl = label or f"{payload[0]:02x}"
        if payload[0] in self.SILENT:
            self.br.send(self.id, self.frame(*payload), lbl, expect=False)
            return None
        r = self.br.query(self.id, self.frame(*payload), payload[0], 0.05, label=lbl)
        return r[1] if r else None

    def query(self, *payload: int, code: int | None = None, timeout: float = 0.05, retries: int = 3):
        for _ in range(retries):
            r = self.br.query(self.id, self.frame(*payload), payload[0] if code is None else code, timeout)
            if r:
                return r[1]
        return None

    def sample(self, code: int, cancelled):
        """One response and its bridge-clock observation time, or None."""
        return self.br.stream_query(self.id, self.frame(code), code, cancelled)

    def try_f5(self, axis: int, rpm: int, acc: int) -> bool:
        data = self.frame(0xF5, rpm >> 8, rpm & 0xFF, acc, *i24(axis))
        return self.br.try_stream(self.id, data, "F5")

    # ---------- reads ----------
    def pos(self) -> int | None:
        r = self.query(0x31)
        return signed(r[1:7]) if r and len(r) == 8 else None

    def require_pos(self) -> int:
        """0x31, or ConnectionError when every try went unanswered: for arithmetic on it (a dropped
        reply must stop the run with a name, not a TypeError in the middle of it)."""
        p = self.pos()
        if p is None:
            raise ConnectionError(f"servo {self.id}: no reply to 0x31 in 3 tries")
        return p

    def raw35(self) -> int | None:
        r = self.query(0x35)
        return signed(r[1:7]) if r and len(r) == 8 else None

    def rpm(self) -> int | None:
        r = self.query(0x32)
        return signed(r[1:3]) if r and len(r) == 4 else None

    def err(self) -> int | None:
        r = self.query(0x39)
        return signed(r[1:5]) if r and len(r) == 6 else None

    def enabled(self) -> int | None:
        r = self.query(0x3A)
        return r[1] if r else None

    def stalled(self) -> int | None:
        r = self.query(0x3E)
        return r[1] if r else None

    def run_status(self) -> int | None:
        r = self.query(0xF1)
        return r[1] if r else None

    def version(self) -> str | None:
        r = self.query(0x40)
        return r.hex() if r else None

    def cfg(self, code: int, sub: int | None = None) -> bytes | None:
        r = self.query(0x00, code, *([] if sub is None else [sub]), code=code)
        return r[1:-1] if r else None

    def snapshot(self) -> dict[str, str | int | None]:
        snap: dict[str, str | int | None] = {f"{c:02X}": (self.cfg(c) or b"").hex() for c in CONFIG_CODES}
        for c in (0x96, 0x97):
            for s in (0, 1):
                snap[f"{c:02X}/{s}"] = (self.cfg(c, s) or b"").hex()
        snap["40"] = self.version()
        snap["3A"] = self.enabled()
        snap["35"] = self.raw35()
        snap["31"] = self.pos()
        return snap

    def save_snapshot(self, path: Path) -> None:
        snap = self.snapshot()  # 先讀回再開檔：讀取失敗時不留下空檔
        with open(path, "w") as f:
            json.dump(snap, f, indent=1)

    # ---------- config writes（逐項讀回驗證）----------
    def _verify(self, code: int, want: bytes, sub: int | None = None):
        got = self.cfg(code, sub)
        if got is None or not got.endswith(want):
            raise RuntimeError(f"cfg {code:02X}/{sub} want {want.hex()} got {got and got.hex()}")

    def set_mode(self, mode: int):
        self.send(0x82, mode)
        time.sleep(0.15)
        self._verify(0x82, bytes([mode]))

    def set_current(self, ma: int, save: bool = False) -> float:
        """不存 flash 的形式（DLC=5，尾 00）；save=True 用存檔形式（無尾 00，驅動器寫 flash，約 5 ms 才回下一個讀取）。
        回傳寫入後第一個讀取回覆的毫秒數：存檔形式慢（≈5 ms），不存檔形式快（<1 ms）。"""
        self.send(0x83, ma >> 8, ma & 0xFF, *([] if save else [0x00]))
        t = time.monotonic()
        got = self.cfg(0x83)
        took = (time.monotonic() - t) * 1e3
        if got is None or not got.endswith(ma.to_bytes(2, "big")):
            raise RuntimeError(f"cfg 83 want {ma.to_bytes(2, 'big').hex()} got {got and got.hex()}")
        return took

    def set_microstep(self, n: int):
        assert 1 <= n <= 255
        self.send(0x84, n)
        time.sleep(0.05)
        self._verify(0x84, bytes([n]))

    def set_pid(self, code: int, kp: int, ki: int, kd: int, kv: int):
        """code=0x96 vFOC / 0x97 CLOSE。"""
        a = kp.to_bytes(2, "big") + ki.to_bytes(2, "big")
        b = kd.to_bytes(2, "big") + kv.to_bytes(2, "big")
        self.send(code, 0x00, *a)
        time.sleep(0.03)
        self.send(code, 0x01, *b)
        time.sleep(0.05)
        self._verify(code, a, 0)
        self._verify(code, b, 1)

    def enable(self, on: bool = True):
        self.send(0xF3, 1 if on else 0)
        time.sleep(0.05)
        if self.enabled() != (1 if on else 0):
            raise RuntimeError("enable state mismatch")

    def zero(self):
        self.send(0x92)
        time.sleep(0.05)

    # ---------- motion（no-ack，送出即返回；板上時間戳在 Capture.sends）----------
    def speed(self, rpm: int, acc: int, label: str = "F6", run_s: float | None = None):
        """rpm > 0 = CW = axis 增加。run_s：驅動器自己計時停（DLC 8，單位 10 ms，含加減速的總時間）——頁面或主機消失也不會一直轉。"""
        d = 0x80 if rpm > 0 else 0x00
        v = min(abs(rpm), 3000)
        self.send(0xF6, d | (v >> 8), v & 0xFF, acc, *([] if run_s is None else i24(round(run_s * 100))), label=label)

    def speed_stop(self, acc: int = 240):
        self.send(0xF6, 0, 0, acc, label="F6stop")

    def f5(self, axis: int, rpm: int, acc: int, label: str = "F5"):
        self.send(0xF5, rpm >> 8, rpm & 0xFF, acc, *i24(axis), label=label)

    def f4(self, rel: int, rpm: int, acc: int, label: str = "F4"):
        self.send(0xF4, rpm >> 8, rpm & 0xFF, acc, *i24(rel), label=label)

    def fd(self, pulses: int, rpm: int, acc: int, label: str = "FD"):
        d = 0x80 if pulses > 0 else 0x00
        self.send(0xFD, d | (rpm >> 8), rpm & 0xFF, acc, *abs(pulses).to_bytes(3, "big"), label=label)

    def fe(self, abs_pulses: int, rpm: int, acc: int, label: str = "FE"):
        self.send(0xFE, rpm >> 8, rpm & 0xFF, acc, *i24(abs_pulses), label=label)

    def safe_stop(self):
        """所有運動指令的減速停止版（acc≠0），對閒置中的模式無害。"""
        # 連發同 ID 幀會讓馬達漏收下一個請求（實測 5 連發 → 1 次輪詢逾時），每幀間隔 3 ms
        self.speed_stop(240)
        for c in (0xF4, 0xF5, 0xFD, 0xFE):
            self.br.wait_sent()
            time.sleep(0.003)
            self.send(c, 0, 0, 240, 0, 0, 0, label="stop")
        time.sleep(0.1)
        self.wait_still()

    def wait_still(self, timeout: float = 15.0) -> bool:
        """等到真正靜止：0x32=0 且 0xF1=1 連續 3 次。只看 0xF1 不夠——落後追趕時它回報「停止」（實測 5322 RPM 時仍 =1）。
        運轉中寫設定（0x83/0x9D/F3…）會被拒，寫之前必須先等這個。"""
        end, n = time.time() + timeout, 0
        while time.time() < end:
            n = n + 1 if self.rpm() == 0 and self.run_status() == 1 else 0
            if n >= 3:
                return True
            time.sleep(0.02)
        return False
