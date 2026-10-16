"""0x9D 觸發判據與觸發後行為。

轉子鎖死法：電流上限 20 mA（< 啟動摩擦 40–70 mA，轉子不動）→ F6 定速 acc0 時內部目標以精確定速跑走，
落後 = 指令積分（線性、無轉子動態干擾）。用不同 (轉速, 視窗 W, 門檻 E) 分辨兩種判據：
  (a) |誤差| > E 持續 W → 觸發時刻 = E/r + W
  (b) W 內誤差增量 > E   → r·W < E 時永不觸發；否則觸發時刻 = E/r（與 W 無關）
未觸發時以 F3 失能→致能清掉落後（本檔另測此法是否真的清得掉），再恢復電流，追趕量 ≤ 2.5 圈。
"""
from __future__ import annotations

import time

from .servo import AXIS_PER_REV, Servo
from .tests import Rec
from .tests3 import set_9d, watch

STUCK_MA = 20
RUN_MA = 3000


def release(s: Servo, label: str = "release", timeout: float = 3.0) -> float | None:
    """0x3D 後高頻讀 0x3A，回傳自動重新致能所需秒數（未恢復回 None）。"""
    s.send(0x3D, label=label)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if s.enabled() == 1 and s.stalled() == 0:
            return time.time() - t0
        time.sleep(0.005)
    return None


def _stuck(s: Servo, protect):
    s.safe_stop()
    if s.stalled():
        release(s)
    s.set_current(STUCK_MA)
    set_9d(s, *(True, *protect) if protect else (False,))
    s.enable(True)
    time.sleep(0.2)


def _run_until_trip(s: Servo, rpm: int, tmax: float, label: str) -> float | None:
    s.speed(rpm, 0, label=label)
    t0 = time.time()
    n = 0
    while time.time() - t0 < tmax:
        n += 1
        if n % 5 == 0:
            s.err()
        if s.stalled() == 1:
            s.speed_stop(0)
            return time.time() - t0
    s.speed_stop(0)
    return None


def _clear_lag_f3(s: Servo, label: str):
    s.wait_still(3.0)
    s.send(0xF3, 0, label=f"{label}:F3off")
    time.sleep(0.1)
    s.send(0xF3, 1, label=f"{label}:F3on")
    time.sleep(0.2)


def criterion(s: Servo, cases=((60, 20, 180), (60, 40, 180), (120, 20, 180), (60, 10, 90), (30, 20, 180)),
              tmax: float = 2.5):
    """每個 case：(轉速 RPM, 視窗 ×15 ms, 門檻 deg@28000/圈)。"""
    host = []
    with Rec(s) as r:
        for rpm, w, deg in cases:
            tag = f"cr:{rpm}:{w}:{deg}"
            _stuck(s, (w, deg))
            s.err()
            trip = _run_until_trip(s, rpm, tmax, f"{tag}:go")
            e_end = s.err()
            if trip is not None:
                back = release(s, f"{tag}:release")
            else:
                back = None
                _clear_lag_f3(s, tag)
            host.append(dict(rpm=rpm, window=w, deg=deg, trip_host_s=trip, err39_end=e_end,
                             reenable_s=back, err39_after=s.err()))
        s.safe_stop()
        set_9d(s, False)
        s.set_current(RUN_MA)
    return r.cap, {"cases": [list(c) for c in cases], "stuck_ma": STUCK_MA, "host": host}


def triggered(s: Servo):
    """觸發後：(A) F3 能否代替 0x3D 解除；(B) 觸發期間送的 F5 會不會在解除後被執行；(C) 解除後是否追趕。"""
    notes = {}
    with Rec(s) as r:
        # A：觸發 → 恢復電流 → F3 1
        _stuck(s, (10, 30.0))
        notes["A_trip"] = _run_until_trip(s, 120, 2.0, "tr:A:go")
        s.send(0x83, RUN_MA >> 8, RUN_MA & 0xFF, 0, label="tr:A:restore")
        notes["A_ma"] = (s.cfg(0x83) or b"").hex()
        s.send(0xF3, 1, label="tr:A:F3on")
        watch(s, 2.0)
        notes["A_after_F3"] = dict(stall=s.stalled(), en=s.enabled())
        notes["A_release_s"] = release(s, "tr:A:release") if notes["A_after_F3"]["stall"] else None
        watch(s, 1.0)
        # B：觸發 → 觸發中送 F5 +1 圈 → 恢復電流 → 0x3D → 看是否執行
        _stuck(s, (10, 30.0))
        s.zero()
        notes["B_trip"] = _run_until_trip(s, 120, 2.0, "tr:B:go")
        s.f5(AXIS_PER_REV, 300, 240, label="tr:B:F5_while_tripped")
        watch(s, 0.5)
        s.set_current(RUN_MA)
        notes["B_release_s"] = release(s, "tr:B:release")
        watch(s, 2.5)
        notes["B_pos_after"] = s.pos()
        s.safe_stop()
    set_9d(s, False)
    s.set_current(RUN_MA)
    return r.cap, {"notes": notes}


def lag_clear(s: Servo, lag_s: float = 0.5, rpm: int = 60):
    """無保護時能否不靠 0x3D 清掉落後：鎖死轉子累積 rpm×lag_s 的落後 → F3 0/1 → 恢復電流 → 看有無追趕。
    對照組：不做 F3 直接恢復電流（落後 0.5 圈，追趕無害）。"""
    notes = {}
    with Rec(s) as r:
        for variant in ("f3_cycle", "none"):
            _stuck(s, None)
            s.zero()
            s.speed(rpm, 0, label=f"lc:{variant}:go")
            time.sleep(lag_s)
            s.speed_stop(0)
            time.sleep(0.2)
            e0 = s.err()
            if variant == "f3_cycle":
                _clear_lag_f3(s, f"lc:{variant}")
            e1 = s.err()
            s.send(0x83, RUN_MA >> 8, RUN_MA & 0xFF, 0, label=f"lc:{variant}:restore")
            watch(s, 1.5)
            notes[variant] = dict(err39_lagged=e0, err39_before_restore=e1, pos_after=s.pos(), err39_end=s.err())
        s.safe_stop()
    return r.cap, {"notes": notes, "lag_s": lag_s, "rpm": rpm}
