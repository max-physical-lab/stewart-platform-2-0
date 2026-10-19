"""匯流排服務能力、自動回報、同步/廣播/群組、到位門檻、定時 F6：6 顆共用匯流排前必須懂的行為。"""
from __future__ import annotations

import time

from .servo import AXIS_PER_REV, Servo, i24
from .tests import Rec

RUN_MA = 3000


def service(s: Servo, reps: int = 12):
    """馬達每 1 ms 服務一個請求。問：別的 ID 的幀、自己 ID 的靜音幀（no-ack 運動指令）會不會也佔 tick？
    每次試驗：背靠背送 k 幀（T），緊接一個 0x32 查詢（Q），量查詢的回覆延遲；own_reply 另數回覆有無遺失。"""
    other = Servo(s.br, 4)
    kinds = {"other_id": (4, other.frame(0x31)),
             "own_silent": (s.id, s.frame(0xF6, 0, 0, 240)),  # 靜止中的 F6 停止：無害、無回覆
             "own_reply": (s.id, s.frame(0x30))}
    s.br.capture()  # the frames go to br.cap until end_capture
    for kind, (cid, fr) in kinds.items():
        for k in (0, 1, 2, 4, 6):
            for _ in range(reps):
                for _ in range(k):
                    s.br.send(cid, fr, f"sv:{kind}:{k}:x", expect=False)
                s.br.query(s.id, s.frame(0x32), 0x32, 0.1, label=f"sv:{kind}:{k}")
                time.sleep(0.03)
    time.sleep(0.1)
    return s.br.end_capture(), {"reps": reps, "ks": [0, 1, 2, 4, 6]}


def autoreport(s: Servo, periods=(1, 5, 10)):
    """0x01 自動回報 0x31：週期準度、抖動；開著時查詢會不會撞幀/延遲。結束一律關閉並確認靜默。"""
    cap = s.br.capture()
    try:
        for per in periods:
            ack = s.send(0x01, 0x31, per >> 8, per & 0xFF, label=f"ar:{per}:on")
            time.sleep(1.0)
            s.br.send(s.id, s.frame(0x3A), f"ar:{per}:queries", expect=True)
            for _ in range(40):
                s.query(0x32, retries=1)
                time.sleep(0.02)
            s.send(0x01, 0x31, 0, 0, label=f"ar:{per}:off")
            time.sleep(0.4)
            cap.errors.append(f"N ack {per} {ack and ack.hex()}")
    finally:
        s.send(0x01, 0x31, 0, 0, label="ar:off:final")
        time.sleep(0.5)
    s.br.send(s.id, s.frame(0x3A), "ar:silence_check", expect=True)
    time.sleep(0.5)
    return s.br.end_capture(), {"periods": list(periods)}


def _f5(br, cid: int, axis: int, rpm: int, acc: int, label: str):
    """F5 送到任意 ID（含廣播 0、群組 ID），CRC 依該 ID 計算。"""
    fr = Servo(br, cid).frame(0xF5, rpm >> 8, rpm & 0xFF, acc, *i24(axis))
    br.send(cid, fr, label, expect=False)


def sync(s: Servo):
    """0x4A 同步旗標 + 0x4B 廣播觸發；同步中停止指令會不會也被扣住；廣播 ID 0；群組 ID 0x8D。"""
    br = s.br
    R = AXIS_PER_REV
    with Rec(s) as r:
        try:
            s.zero()
            s.send(0x4A, 1, label="sy:4A:on")
            _f5(br, s.id, R // 2, 600, 0, "sy:A:F5_buffered")
            time.sleep(0.5)
            br.send(0, bytes([0x4B, 0x4B]), "sy:A:trigger", expect=False)
            time.sleep(0.6)
            # 兩個指令先後扣住 → 觸發後執行哪個
            _f5(br, s.id, R, 600, 0, "sy:B:F5_first")
            _f5(br, s.id, 3 * R // 4, 600, 0, "sy:B:F5_second")
            time.sleep(0.4)
            br.send(0, bytes([0x4B, 0x4B]), "sy:B:trigger", expect=False)
            time.sleep(0.8)
            # 同步中：F6 跑起來後送停止、F7 —— 會被扣住嗎
            s.speed(100, 240, label="sy:C:F6_buffered")
            time.sleep(0.2)
            br.send(0, bytes([0x4B, 0x4B]), "sy:C:trigger_run", expect=False)
            time.sleep(0.6)
            s.speed_stop(240)
            time.sleep(0.5)
            s.send(0xF7, label="sy:C:F7")
            time.sleep(0.5)
            br.send(0, bytes([0x4B, 0x4B]), "sy:C:trigger_stop", expect=False)
            time.sleep(0.6)
        finally:
            s.send(0x4A, 0, label="sy:4A:off")
            s.send(0xF3, 1, label="sy:F3on")
            s.safe_stop()
        # 廣播 ID 0：運動指令會執行嗎；讀取會不會回覆（6 顆同時回會撞）
        _f5(br, 0, 0, 600, 0, "bc:F5_to_0")
        time.sleep(0.6)
        br.send(0, Servo(br, 0).frame(0x32), "bc:read32", expect=False)
        time.sleep(0.1)
        # 群組 ID
        s.send(0x8D, 0x00, 0x50, label="gp:set50")
        g = s.cfg(0x8D)
        _f5(br, 0x50, R // 4, 600, 0, "gp:F5_to_50")
        time.sleep(0.6)
        br.send(0x50, Servo(br, 0x50).frame(0x32), "gp:read32", expect=False)
        time.sleep(0.1)
        s.send(0x8D, 0x00, 0x00, label="gp:restore")
        g0 = s.cfg(0x8D)
    s.safe_stop()
    return r.cap, {"group_set": g and g.hex(), "group_restored": g0 and g0.hex()}


def _set_95(s: Servo, thr: int):
    s.send(0x95, 1, thr >> 8, thr & 0xFF, label=f"95:{thr}")
    if s.cfg(0x95) != bytes([1, thr >> 8, thr & 0xFF]):
        raise RuntimeError("0x95 readback mismatch")


def reach(s: Servo, thresholds=(200, 20, 2000)):
    """0x95 到位門檻 vs 0xF1 狀態 vs 主動完成回覆（暫開 8C 01 01）。F5 45° 300 RPM acc240 去回。"""
    D = AXIS_PER_REV / 360
    with Rec(s) as r:
        try:
            s.zero()
            for ack in (False, True):
                if ack:
                    s.send(0x8C, 1, 1, label="rc:8C:on")
                for thr in thresholds:
                    _set_95(s, thr)
                    for tgt in (round(45 * D), 0):
                        _f5(s.br, s.id, tgt, 300, 240, f"rc:{int(ack)}:{thr}:{tgt}")
                        end = time.time() + 0.6
                        while time.time() < end:
                            s.run_status()
                if ack:
                    s.send(0x8C, 0, 0, label="rc:8C:off")
        finally:
            s.send(0x8C, 0, 0, label="rc:8C:restore")
            _set_95(s, 200)
    time.sleep(0.3)
    return r.cap, {"thresholds": list(thresholds)}


def timed_f6(s: Servo):
    """F6 定時版（DLC=8，runTime×10 ms）：時長準度、到時是減速停還是硬停；可當內建 dead-man。"""
    with Rec(s) as r:
        for rpm, acc, t10 in ((300, 240, 50), (300, 0, 50), (1000, 240, 20)):
            s.send(0xF6, 0x80 | (rpm >> 8), rpm & 0xFF, acc, *t10.to_bytes(3, "big"), label=f"tf:{rpm}:{acc}:{t10}")
            time.sleep(t10 / 100 + rpm * (256 - acc) * 50e-6 * (acc > 0) + 0.8)
        s.safe_stop()
    return r.cap, {}


def reach_stuck(s: Servo, thresholds=(200, 65535)):
    """轉子以 20 mA 鎖死 → F5 +90°：軌跡跑完但實際沒動。完成回覆（8C 01 01）與 0xF1 會不會被 0x95 門檻擋住？
    結束用 F3 0/1 清掉落後（不追趕），再恢復電流與設定。"""
    with Rec(s) as r:
        try:
            s.safe_stop()
            s.set_current(20)
            s.send(0x8C, 1, 1, label="rs:8C:on")
            for thr in thresholds:
                _set_95(s, thr)
                p0 = s.require_pos()
                _f5(s.br, s.id, p0 + AXIS_PER_REV // 4, 300, 240, f"rs:{thr}:F5")
                end = time.time() + 1.0
                while time.time() < end:
                    s.run_status()
                    s.err()
                s.send(0xF3, 0, label=f"rs:{thr}:F3off")
                time.sleep(0.1)
                s.send(0xF3, 1, label=f"rs:{thr}:F3on")
                time.sleep(0.2)
        finally:
            s.send(0x8C, 0, 0, label="rs:8C:off")
            _set_95(s, 200)
            s.set_current(RUN_MA)
    return r.cap, {"thresholds": list(thresholds), "stuck_ma": 20}


def autoreport_load(s: Servo, n: int = 150, burst: int = 6):
    """匯流排忙時自動回報會不會和查詢撞幀：每次先背靠背送 burst 幀給不存在的 ID 4（佔住匯流排），
    緊接 0x32 查詢。對照組：自動回報關閉。數 bus error 告警。"""
    other = Servo(s.br, 4).frame(0x31)
    s.br.capture()  # the frames go to br.cap until end_capture
    try:
        for per in (0, 1):
            s.send(0x01, 0x31, 0, per, label=f"al:{per}:set")
            time.sleep(0.2)
            s.br.send(s.id, s.frame(0x3A), f"al:{per}:start", expect=True)
            for i in range(n):
                for _ in range(burst):
                    s.br.send(4, other, "al:x", expect=False)
                s.br.query(s.id, s.frame(0x32), 0x32, 0.05, label=f"al:{per}:q")
                time.sleep(0.004 + (i % 7) * 0.0007)
            s.br.send(s.id, s.frame(0x3A), f"al:{per}:end", expect=True)
            time.sleep(0.1)
    finally:
        s.send(0x01, 0x31, 0, 0, label="al:off")
        time.sleep(0.3)
    return s.br.end_capture(), {"n": n, "burst": burst}


def rebase(s: Servo, lag_s: float = 0.5, rpm: int = 60):
    """清落後（F3 0/1 或 0x9D 觸發後 0x3D）之後，絕對座標會不會整體偏移？
    鎖死（20 mA）累積 rpm×lag_s 的落後 → 清掉 → 恢復 3 A → 讀 0x31 得 p1 → F5 到 p1（理應不動）。實際移動量 = 座標偏移。"""
    from .tests3 import set_9d
    from .tests4 import release
    out = {}
    with Rec(s) as r:
        for how in ("f3", "release", "f3"):
            s.safe_stop()
            s.set_current(20)
            if how == "release":
                set_9d(s, True, 10, 30.0)
            s.speed(rpm, 0, label=f"rb:{how}:lag")
            if how == "release":
                end = time.time() + 2.0
                while time.time() < end and s.stalled() != 1:
                    pass
            else:
                time.sleep(lag_s)
            s.speed_stop(0)
            time.sleep(0.2)
            e_lag = s.err()
            if how == "release":
                release(s, f"rb:{how}:clear")
                set_9d(s, False)
            else:
                s.send(0xF3, 0, label=f"rb:{how}:clear")
                time.sleep(0.1)
                s.send(0xF3, 1)
                time.sleep(0.2)
            e_clr = s.err()
            s.set_current(RUN_MA)
            p1 = s.require_pos()
            _f5(s.br, s.id, p1, 300, 240, f"rb:{how}:F5_to_p1")
            time.sleep(1.0)
            p2 = s.require_pos()
            out.setdefault(how, []).append(dict(err39_lag=e_lag, err39_cleared=e_clr, p1=p1, p2=p2,
                                                moved_deg=(p2 - p1) / AXIS_PER_REV * 360))
    return r.cap, {"results": out, "lag_s": lag_s, "rpm": rpm}
