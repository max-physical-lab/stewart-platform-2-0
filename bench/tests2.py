"""第二輪探測：主 campaign 暴露出的行為疑點，各自設計乾淨的驗證。"""
from __future__ import annotations

import time

from .servo import AXIS_PER_REV, Servo
from .tests import Rec


def microstep_units(s: Servo, micros=(16, 64, 128), pulses: int = 3200, speed_param: int = 60):
    """固定 FD 脈衝數與 speed 參數，只改 0x84 → 量實際轉角與實際轉速。
    每段等到完全停下（以最壞情況 1 圈/脈衝=3200 估時間再加倍）。"""
    with Rec(s) as r:
        for m in micros:
            s.safe_stop()
            s.set_microstep(m)
            s.enable(True)
            time.sleep(0.3)
            # 最慢情況：speed 被縮成 speed*16/m RPM，脈衝以 3200/圈計
            rpm_min = speed_param * 16 / max(micros)
            wait = (pulses / 3200) * 60 / rpm_min * 1.3 + 0.8
            s.fd(pulses, speed_param, 0, label=f"mu:{m}:fwd:{pulses}")
            time.sleep(wait)
            s.fd(-pulses, speed_param, 0, label=f"mu:{m}:rev:{-pulses}")
            time.sleep(wait)
        s.set_microstep(16)
    return r.cap, {"micros": list(micros), "pulses": pulses, "speed_param": speed_param}


def coast_probe(s: Servo, ma_run: int = 3000):
    """找能讓轉子「失去力矩自由滑行」的方法，量摩擦用。逐一嘗試並記錄讀回值。"""
    notes = []
    with Rec(s) as r:
        # (a) F5 長行程途中 F3 失能
        s.zero()
        s.f5(40 * AXIS_PER_REV, 1000, 240, label="cp:a:F5go"); time.sleep(0.8)
        s.send(0xF3, 0, label="cp:a:release"); time.sleep(2.0)
        s.safe_stop(); s.send(0xF3, 1, label="cp:a:enable"); time.sleep(0.5)
        # (b) F6 運轉中電流設 50 mA（不存檔）
        s.speed(1000, 240, label="cp:b:spin"); time.sleep(1.4)
        s.send(0x83, 0, 50, 0, label="cp:b:release"); time.sleep(2.0)
        s.speed_stop(240); s.br.wait_sent(); time.sleep(0.003)
        s.send(0x83, ma_run >> 8, ma_run & 0xFF, 0, label="cp:b:restore"); time.sleep(0.8)
        # (c) F6 運轉中 F7 緊急停止（≤1000 RPM 手冊允許）：看是煞停還是滑行
        s.speed(600, 240, label="cp:c:spin"); time.sleep(1.2)
        s.send(0xF7, label="cp:c:release"); time.sleep(1.5)
        s.safe_stop(); s.send(0xF3, 1, label="cp:c:enable"); time.sleep(0.5)
    # 無輪詢下讀回：電流設定在運轉中是否生效
    s.speed(300, 240); time.sleep(0.6)
    s.send(0x83, 0, 0, 0); time.sleep(0.1)
    notes.append(dict(step="0x83=0 while spinning", readback=(s.cfg(0x83) or b"").hex(), rpm=s.rpm()))
    s.speed_stop(240); time.sleep(0.5)
    s.set_current(ma_run)
    notes.append(dict(step="restored", readback=(s.cfg(0x83) or b"").hex(), enabled=s.enabled()))
    return r.cap, {"notes": notes}


def slow_at_microstep(s: Servo, micro: int, rpm_actual: int = 10):
    """真的設定 0x84 後做低速勻速一圈去回（第一版 micro_tests 漏設細分，資料已作廢）。"""
    from .tests import sweep_slow
    s.safe_stop()
    s.set_microstep(micro)
    s.enable(True)
    time.sleep(0.3)
    try:
        cap, meta = sweep_slow(s, micro, rpm_actual)
    finally:
        s.set_microstep(16)
    meta["microstep_verified"] = micro
    return cap, meta


def min_current(s: Servo, ma_list, rpms, ma_run: int, hold: float = 1.2):
    """滑行不可行（運轉中失能/改電流/改上限皆被忽略，F7 是煞停）→ 改量「維持轉速所需的最小電流」：
    停止狀態下設電流上限（運轉中寫入會被拒），再以 F6 跑，看實際轉速是否跟上。結果 = 摩擦+頓轉的等效電流。"""
    with Rec(s) as r:
        for v in rpms:
            for ma in ma_list:
                s.safe_stop()
                s.set_current(ma)
                s.speed(v, 240, label=f"mc:{v}:{ma}:run")
                time.sleep(v * 16 * 50e-6 + hold)
                s.speed_stop(240)
                time.sleep(v * 16 * 50e-6 + 0.3)
        s.safe_stop()
        s.set_current(ma_run)
    return r.cap, {"ma_list": list(ma_list), "rpms": list(rpms), "hold": hold}
