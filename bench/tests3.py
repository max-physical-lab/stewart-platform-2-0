"""保護機制：0x9D 位置超差、0x98 心跳、對「落後累積 → 全速追趕」失控的效果。

所有狀態讀取（0x39/0x3E/0x3A/0xF1）在輪詢中以 Q 進行，回覆帶板上時戳進 capture，
分析端直接從 frames 解碼，不用 host 時間。落後量上限 ~8 圈（安全）。
"""
from __future__ import annotations

import time

from .servo import AXIS_PER_REV, Servo
from .tests import Rec

DEG9D = 28000 / 360  # 0x9D 誤差單位：28000 = 360°（與 0x39 的 51200 = 360° 不同）


def set_9d(s: Servo, on: bool, window_15ms: int = 20, err_deg: float = 180):
    """欄位以手冊單位傳入（視窗 ×15 ms、門檻 28000=360°）——實測真值見 README：視窗 ×20 ms、門檻 ≈36000=360°。
    關閉時欄位一併歸零（= 出廠值）。"""
    if not on:
        window_15ms, err_deg = 0, 0
    e = round(err_deg * DEG9D)
    s.send(0x9D, 1 if on else 0, window_15ms >> 8, window_15ms & 0xFF, e >> 8, e & 0xFF, label=f"9D:{int(on)}")
    time.sleep(0.05)
    got = s.cfg(0x9D)
    want = bytes([1 if on else 0, window_15ms >> 8, window_15ms & 0xFF, e >> 8, e & 0xFF])
    if got != want:
        raise RuntimeError(f"0x9D want {want.hex()} got {got and got.hex()}")


def set_98(s: Servo, ms: int):
    s.send(0x98, *ms.to_bytes(4, "big"), label=f"98:{ms}")
    time.sleep(0.05)
    if s.cfg(0x98) != ms.to_bytes(4, "big"):
        raise RuntimeError("0x98 readback mismatch")


def watch(s: Servo, dur: float, every: float = 0.05):
    """dur 秒內每 every 秒讀一輪狀態（回覆進 capture）。"""
    end = time.time() + dur
    while time.time() < end:
        s.err(); s.stalled(); s.enabled(); s.run_status()
        time.sleep(every)


def prepare(s: Servo, ma: int, protect):
    s.safe_stop()
    s.send(0x3D)  # 若上一輪觸發保護，先解除
    s.set_current(ma)
    if protect:
        set_9d(s, True, *protect)
    else:
        set_9d(s, False)
    s.enable(True)
    time.sleep(0.3)
    s.zero()


def runaway(s: Servo, cmd: str, protect=None, ma_run: int = 3000, ma_low: int = 100):
    """低電流上限下下指令 → 轉子跟不上（落後累積）→ 恢復電流 → 看追趕或保護，再嘗試 0x3D 解除。
    cmd='F6'：600 RPM acc240 跑 0.5 s 再停（指令總量 ≈9.8 圈、實際 ≈2.4 圈）。
    cmd='F5'：目標 +8 圈、1000 RPM acc240。"""
    prepare(s, ma_run, protect)
    with Rec(s) as r:
        watch(s, 0.2)
        s.set_current(ma_low)
        if cmd == "F6":
            s.speed(600, 240, label="rw:F6go")
            watch(s, 0.5 + 0.48)
            s.speed_stop(240)
        else:
            s.f5(8 * AXIS_PER_REV, 1000, 240, label="rw:F5go")
        watch(s, 1.5)
        s.send(0x83, ma_run >> 8, ma_run & 0xFF, 0, label="rw:restore")  # 運轉中會被拒，讀回才知道
        s.cfg(0x83)
        watch(s, 2.0)
        s.send(0x3D, label="rw:release")
        watch(s, 2.0)
        s.send(0xF3, 1, label="rw:enable")
        watch(s, 1.5)
    s.safe_stop()
    s.send(0x3D)
    s.set_current(ma_run)
    set_9d(s, False)
    s.enable(True)
    return r.cap, {"cmd": cmd, "protect": list(protect) if protect else None, "ma_low": ma_low, "ma_run": ma_run}


def false_trigger(s: Servo, protect, ma_run: int = 3000):
    """緊的保護設定下跑最激進的正常動作（acc0 大步階、acc0 起停），看會不會誤觸發。"""
    prepare(s, ma_run, protect)
    D = AXIS_PER_REV / 360
    with Rec(s) as r:
        for size in (45, 180, 360):
            for tgt in (round(size * D), 0):
                s.f5(tgt, 3000, 0, label=f"ft:F5:{size}:{tgt}")
                watch(s, 0.4)
        s.speed(1000, 0, label="ft:F6:1000:acc0")
        watch(s, 0.6)
        s.speed_stop(0)  # 1000 RPM 急停：內部目標瞬停、轉子過衝
        watch(s, 0.6)
        s.speed(-3000, 0, label="ft:F6:-3000:acc0")  # vFOC 3000 RPM 有 ±25% 極限環
        watch(s, 0.6)
        s.speed_stop(240)  # acc240 減速 ≈2.4 s
        watch(s, 3.0)
    s.safe_stop()
    s.send(0x3D)
    set_9d(s, False)
    s.enable(True)
    return r.cap, {"protect": list(protect)}


def heartbeat(s: Servo, ms: int = 300, ma_run: int = 3000):
    """0x98 心跳：F6 100 RPM 後 (a) 持續輪詢 0x31 讀取 2 s、(b) 完全靜默 2 s，看哪個會觸發停止。"""
    prepare(s, ma_run, None)
    set_98(s, ms)
    try:
        with Rec(s) as r:
            s.speed(100, 240, label="hb:F6go:polling")
            time.sleep(2.0)
        cap_a = r.cap
        s.speed(100, 240, label="hb:F6go:silent")
        time.sleep(2.0)  # 完全沒有任何幀
        silent = dict(pos_after=s.pos(), rpm_after=s.rpm(), status=s.run_status(), en=s.enabled())
    finally:
        s.safe_stop()
        set_98(s, 0)
        s.enable(True)
    return cap_a, {"ms": ms, "silent": silent}
