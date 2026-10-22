"""測試原語：每個函式只負責「下指令 + 錄原始資料」，不做分析（分析在 report.py 的 analyze() 與 metrics*.py 讀檔做）。

每個測試在 1 kHz 0x31 輪詢下執行（馬達 CAN 服務是 1 kHz tick，輪詢再快也只有 ~997 µs），
所有送出的指令都帶板上時間戳，事件標籤寫進 label 讓分析端切段。
"""
from __future__ import annotations

import math
import time

from .servo import AXIS_PER_REV, Servo

DEG = AXIS_PER_REV / 360.0


class Rec:
    """包住一段 1 kHz 輪詢 capture。"""

    def __init__(self, s: Servo):
        self.s, self.br = s, s.br
        self.poll = s.frame(0x31)

    def __enter__(self):
        self.cap = self.br.capture()
        self.br.poll(self.s.id, self.poll, 1000, 10_000_000)
        time.sleep(0.15)
        return self

    def __exit__(self, *exc):
        time.sleep(0.05)
        self.br.poll_stop(self.s.id, self.poll)
        self.cap = self.br.end_capture()
        return False



def latency(s: Servo, codes=(0x30, 0x31, 0x32, 0x35, 0x39, 0x3A, 0xF1), n: int = 200):
    """無輪詢下逐一查詢：板上 K(送出) → F(回覆) = 請求-回覆往返（含馬達處理）。"""
    s.br.capture()  # the frames go to br.cap until end_capture
    for c in codes:
        for _ in range(n):
            s.br.query(s.id, s.frame(c), c, 0.02)
    for _ in range(n):
        s.br.query(s.id, s.frame(0x00, 0x83), 0x83, 0.02)
    return s.br.end_capture(), {"codes": [f"{c:02x}" for c in codes] + ["00/83"], "n": n}


def static(s: Servo, dur: float = 1.5):
    with Rec(s) as r:
        time.sleep(dur)
    return r.cap, {"dur": dur}


def steps(s: Servo, rpm: int, acc: int, sizes_deg=(0.5, 2, 10, 45, 180), reps: int = 2, settle: float = 0.45):
    """從 0 跳到 ±size 再跳回 0；每段 settle 秒。F5 絕對座標。"""
    s.zero()
    with Rec(s) as r:
        for size in sizes_deg:
            for rep in range(reps):
                for sign in (1, -1):
                    tgt = round(sign * size * DEG)
                    s.f5(tgt, rpm, acc, label=f"step:{size}:{sign}:{rep}:go:{tgt}")
                    time.sleep(settle + size / (6 * rpm))
                    s.f5(0, rpm, acc, label=f"step:{size}:{sign}:{rep}:back:0")
                    time.sleep(settle + size / (6 * rpm))
    return r.cap, {"rpm": rpm, "acc": acc, "sizes_deg": list(sizes_deg), "reps": reps, "settle": settle}


def repeat(s: Servo, rpm: int = 300, acc: int = 200, targets_deg=(0, 120, 240), reps: int = 4, settle: float = 0.5):
    """每個目標各從兩側（-30°、+30° 外）逼近 reps 次 → 重複性與方向相依（滯後）。"""
    s.zero()
    with Rec(s) as r:
        for rep in range(reps):
            for tgt in targets_deg:
                for side in (-1, 1):
                    pre = round((tgt + side * 30) * DEG)
                    s.f5(pre, rpm, acc, label=f"rep:pre:{tgt}:{side}:{rep}:{pre}")
                    time.sleep(0.25)
                    t = round(tgt * DEG)
                    s.f5(t, rpm, acc, label=f"rep:go:{tgt}:{side}:{rep}:{t}")
                    time.sleep(settle)
        s.f5(0, rpm, acc, label="rep:home:0")
        time.sleep(0.5)
    return r.cap, {"rpm": rpm, "acc": acc, "targets_deg": list(targets_deg), "reps": reps, "settle": settle}


def speed_sweep(s: Servo, rpms, acc: int = 240, hold: float = 0.8):
    """F6 速度模式，每階正反各一次（淨位移≈0）。"""
    with Rec(s) as r:
        for v in rpms:
            for sign in (1, -1):
                s.speed(sign * v, acc, label=f"spd:{sign * v}:run")
                ramp = v * (256 - acc) * 50e-6 if acc else 0
                time.sleep(ramp + hold)
                s.speed_stop(acc)
                r.br.wait_sent()
                time.sleep(ramp + 0.25)
    return r.cap, {"rpms": list(rpms), "acc": acc, "hold": hold}


def accel(s: Servo, cases, hold: float = 0.3):
    """cases = [(rpm, acc)]：從靜止以 acc 加速到 rpm，停留 hold，再以同 acc 減速。"""
    with Rec(s) as r:
        for i, (v, acc) in enumerate(cases):
            sign = 1 if i % 2 == 0 else -1
            ramp = v * (256 - acc) * 50e-6 if acc else 0
            s.speed(sign * v, acc, label=f"acc:{sign * v}:{acc}:run")
            time.sleep(ramp + hold)
            # acc=0 高速急停不建議 → 減速一律至少 acc=200
            s.speed_stop(max(acc, 200) if v > 1000 else acc)
            time.sleep(max(ramp, v * 56 * 50e-6) + 0.35)
    return r.cap, {"cases": [list(c) for c in cases], "hold": hold}


def coast(s: Servo, rpms=(200, 500, 1000), spin: float = 0.6, free: float = 2.0):
    """轉到 rpm 後 F3 失能 → 自由滑行減速 → 摩擦模型。≤1000 RPM 以免反電動勢灌回電源。"""
    with Rec(s) as r:
        for i, v in enumerate(rpms):
            sign = 1 if i % 2 == 0 else -1
            s.speed(sign * v, 240, label=f"coast:{sign * v}:spin")
            time.sleep(v * 16 * 50e-6 + spin)
            s.send(0xF3, 0, label=f"coast:{sign * v}:release")
            time.sleep(free)
            s.speed_stop(0)
            s.send(0xF3, 1, label=f"coast:{sign * v}:enable")
            time.sleep(0.4)
    return r.cap, {"rpms": list(rpms), "spin": spin, "free": free}


def track(s: Servo, cases, rate_hz: int = 250, rpm: int = 3000, acc: int = 0):
    """F5 即時串流正弦：cases = [(freq_hz, amp_deg)] → 增益/相位（等效頻寬與延遲）。"""
    s.zero()
    with Rec(s) as r:
        for f, amp in cases:
            dur = max(1.5, 3 / f)
            n = int(dur * rate_hz)
            t0 = time.perf_counter()
            for k in range(n + 1):
                tgt = round(amp * DEG * math.sin(2 * math.pi * f * k / rate_hz))
                s.f5(tgt, rpm, acc, label=f"trk:{f}:{amp}:{k}:{tgt}")
                lag = t0 + (k + 1) / rate_hz - time.perf_counter()
                if lag > 0:
                    time.sleep(lag)
            s.f5(0, rpm, acc, label=f"trk:{f}:{amp}:end:0")
            time.sleep(0.4)
    return r.cap, {"cases": [list(c) for c in cases], "rate_hz": rate_hz, "rpm": rpm, "acc": acc}


def commands(s: Servo, microstep: int, rpm: int = 300, acc: int = 230, reps: int = 3):
    """同一個 90° 動作用 F4/F5/FD/FE 各做一次 → 終點精度、時序、脈衝當量（丟步）。"""
    ppr = 200 * microstep
    s.zero()
    with Rec(s) as r:
        q, p = round(90 * DEG), ppr // 4
        for rep in range(reps):
            s.f5(q, rpm, acc, label=f"cmd:F5:{rep}:go:{q}"); time.sleep(0.5)
            s.f5(0, rpm, acc, label=f"cmd:F5:{rep}:back:0"); time.sleep(0.5)
            s.f4(q, rpm, acc, label=f"cmd:F4:{rep}:go:{q}"); time.sleep(0.5)
            s.f4(-q, rpm, acc, label=f"cmd:F4:{rep}:back:{-q}"); time.sleep(0.5)
            s.fd(p, rpm, acc, label=f"cmd:FD:{rep}:go:{p}"); time.sleep(0.5)
            s.fd(-p, rpm, acc, label=f"cmd:FD:{rep}:back:{-p}"); time.sleep(0.5)
        # FE 絕對脈衝：零點在本測試開頭 0x92 設的位置
        for rep in range(reps):
            s.fe(p, rpm, acc, label=f"cmd:FE:{rep}:go:{p}"); time.sleep(0.5)
            s.fe(0, rpm, acc, label=f"cmd:FE:{rep}:back:0"); time.sleep(0.5)
        # 多圈：FD 10 圈去回，看累積丟步
        # FD 執行中不接受新 FD（實測），所以等滿：10 圈 @600 + 兩段 acc230 斜坡 ≈ 1.8 s
        move = 10 * 60 / 600 + 2 * 600 * (256 - 230) * 50e-6 + 0.6
        s.fd(10 * ppr, 600, 230, label=f"cmd:FD10:go:{10 * ppr}"); time.sleep(move)
        s.fd(-10 * ppr, 600, 230, label=f"cmd:FD10:back:{-10 * ppr}"); time.sleep(move)
    return r.cap, {"microstep": microstep, "ppr": ppr, "rpm": rpm, "acc": acc, "reps": reps}


def sweep_slow(s: Servo, microstep: int, rpm_actual: int, revs: float = 1.0):
    """低速勻速轉一圈（正反）→ 速度漣波、編碼器/細分非線性（誤差 vs 角度）。
    speed 參數在 16/32/64 細分 = 實際 RPM，其他細分 actual = speed*16/microstep。"""
    speed_param = rpm_actual if microstep in (16, 32, 64) else max(1, round(rpm_actual * microstep / 16))
    pulses = round(revs * 200 * microstep)
    dur = revs * 60 / rpm_actual
    with Rec(s) as r:
        s.fd(pulses, speed_param, 0, label=f"slow:{microstep}:{rpm_actual}:fwd:{pulses}")
        time.sleep(dur + 0.4)
        s.fd(-pulses, speed_param, 0, label=f"slow:{microstep}:{rpm_actual}:rev:{-pulses}")
        time.sleep(dur + 0.4)
    return r.cap, {"microstep": microstep, "rpm_actual": rpm_actual, "speed_param": speed_param,
                   "pulses": pulses, "revs": revs}


def interrupt(s: Servo, ppr: int = 3200, rpm: int = 300, acc: int = 240):
    """執行中改指令：去 +5 圈途中（0.3 s）送「回 0」→ 哪些指令能即時改目標、哪些會被忽略/排隊。"""
    s.zero()
    far, wait = 5 * AXIS_PER_REV, 5 * 60 / rpm + 2 * rpm * (256 - acc) * 50e-6 + 0.8
    with Rec(s) as r:
        for name, go, back in [
            ("F5", lambda: s.f5(far, rpm, acc, "int:F5:go"), lambda: s.f5(0, rpm, acc, "int:F5:back")),
            ("F4", lambda: s.f4(far, rpm, acc, "int:F4:go"), lambda: s.f4(-far, rpm, acc, "int:F4:back")),
            ("FE", lambda: s.fe(5 * ppr, rpm, acc, "int:FE:go"), lambda: s.fe(0, rpm, acc, "int:FE:back")),
            ("FD", lambda: s.fd(5 * ppr, rpm, acc, "int:FD:go"), lambda: s.fd(-5 * ppr, rpm, acc, "int:FD:back")),
            ("F6", lambda: s.speed(rpm, acc, "int:F6:go"), lambda: s.speed(-rpm, acc, "int:F6:back")),
        ]:
            go(); time.sleep(0.3)
            back(); time.sleep(wait)
            s.safe_stop()
            # 回到零點（若 back 被忽略會停在遠處）
            s.f5(0, 1000, 240, label=f"int:{name}:home:0"); time.sleep(2.0)
    return r.cap, {"ppr": ppr, "rpm": rpm, "acc": acc}


def coast_current(s: Servo, ma_run: int, rpms=(200, 500, 1000), spin: float = 0.6, free: float = 2.0):
    """F3 失能在 F6 運轉中被忽略（實測）→ 改用「運轉中把電流上限設 0（不存檔）」讓馬達失去力矩自由滑行。"""
    with Rec(s) as r:
        for i, v in enumerate(rpms):
            sign = 1 if i % 2 == 0 else -1
            s.speed(sign * v, 240, label=f"coast:{sign * v}:spin")
            time.sleep(v * 16 * 50e-6 + spin)
            s.send(0x83, 0, 0, 0, label=f"coast:{sign * v}:release")
            time.sleep(free)
            s.speed_stop(240)
            s.br.wait_sent()
            time.sleep(0.003)
            s.send(0x83, ma_run >> 8, ma_run & 0xFF, 0, label=f"coast:{sign * v}:restore")
            time.sleep(0.5)
    return r.cap, {"rpms": list(rpms), "spin": spin, "free": free, "ma_run": ma_run, "method": "current=0"}


def frame_offset(s: Servo):
    """驗證：F6 之後內部目標與實際位置的差（0x39）會不會被 0x92 清掉、是否讓絕對指令整體偏移。
    每一步都在無輪詢下讀 0x31/0x39，結果直接放進 meta（另附輪詢 capture 供目視）。"""
    steps = []

    def snap(tag):
        time.sleep(0.4)
        steps.append(dict(tag=tag, pos=s.pos(), err39=s.err()))

    snap("start")
    s.speed(200, 240, "F6"); time.sleep(0.7); s.speed_stop(240); snap("after F6 spin+stop")
    p = s.require_pos(); s.f5(p, 300, 240, "F5 to current 0x31"); snap("after F5 to current 0x31")
    s.zero(); snap("after 0x92")
    s.f5(0, 300, 240, "F5 0"); snap("after F5 0")
    s.f5(round(90 * DEG), 300, 240, "F5 +90"); snap("after F5 +90deg")
    s.f5(0, 300, 240, "F5 0"); snap("after F5 0 again")
    s.speed(200, 240, "F6"); time.sleep(0.7); s.speed_stop(240); snap("after 2nd F6")
    s.f4(0, 300, 240, "F4 0"); snap("after F4 rel 0")
    s.zero(); snap("after 2nd 0x92")
    s.f5(0, 300, 240, "F5 0"); snap("after F5 0 (2nd frame)")
    return s.br.capture() and s.br.end_capture(), {"steps": steps}
