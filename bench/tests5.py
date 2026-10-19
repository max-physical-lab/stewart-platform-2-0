"""第三輪：0x9D 觸發中的 bus error 定位、0x98 心跳細節。"""
from __future__ import annotations

import time

from .servo import AXIS_PER_REV, Servo
from .tests import Rec
from .tests3 import set_98, watch
from .tests4 import RUN_MA, _run_until_trip, _stuck, release
from .tests3 import set_9d


def triggered_trace(s: Servo):
    """觸發中逐一送各類指令，每步後讀匯流排計數，定位 bus error 來源。"""
    trace = []

    def mark(tag):
        trace.append((tag, time.time(), s.br.status()))

    with Rec(s) as r:
        _stuck(s, (10, 30.0))
        mark("armed")
        trace.append(("trip_s", _run_until_trip(s, 120, 2.0, "tt:go"), None))
        mark("tripped")
        watch(s, 0.3); mark("reads_while_tripped")
        s.send(0x83, RUN_MA >> 8, RUN_MA & 0xFF, 0, label="tt:0x83"); time.sleep(0.2); mark("0x83")
        s.send(0xF3, 1, label="tt:F3on"); time.sleep(0.3); mark("F3on")
        s.f5(AXIS_PER_REV, 300, 240, label="tt:F5"); time.sleep(0.3); mark("F5")
        s.speed(60, 240, label="tt:F6"); time.sleep(0.3); mark("F6")
        s.speed_stop(0); time.sleep(0.1)
        s.send(0x3D, label="tt:release"); time.sleep(0.15); mark("3D+150ms")
        time.sleep(0.2); mark("3D+350ms")
        time.sleep(1.3); mark("3D+1650ms")
        watch(s, 0.5); mark("end")
    s.safe_stop()
    set_9d(s, False)
    return r.cap, {"trace": trace}


def _keepalive(s: Servo, dur: float):
    end = time.time() + dur
    while time.time() < end:
        s.rpm()
        time.sleep(0.05)


def _silent_dist(s: Servo, silent: float = 1.0) -> float:
    """最後一次讀取 = 靜默起點；回傳靜默期間轉了幾圈。"""
    p0 = s.require_pos()
    time.sleep(silent)
    return (s.require_pos() - p0) / AXIS_PER_REV


def heartbeat2(s: Servo, ms: int = 300):
    """心跳停止的時機與減速、其他 ID 流量算不算心跳、F5 中途被停後的語意。
    無輪詢（輪詢本身就是心跳）：只在邊界讀位置，靜默距離 / 轉速 = 停下前多跑的時間。"""
    s.safe_stop()
    s.set_current(RUN_MA)
    set_98(s, ms)
    out = []
    try:
        for rpm, acc in ((100, 240), (300, 240), (300, 0)):
            s.speed(rpm, acc, label=f"hb2:{rpm}:{acc}")
            _keepalive(s, 0.3 + (rpm * (256 - acc) * 50e-6 if acc else 0))
            d = _silent_dist(s)
            out.append(dict(case="silent", rpm=rpm, acc=acc, dist_rev=d, run_ms=d / (rpm / 60) * 1e3,
                            status=s.run_status(), en=s.enabled(), stall=s.stalled()))
            s.safe_stop()
        # 其他 ID 的流量（ID 4 不存在，ping-pong 每幀 5 ms 逾時 → 約 200 幀/s）
        s.speed(100, 240)
        _keepalive(s, 0.5)
        poll4 = bytes([0x31, (4 + 0x31) & 0xFF])
        p0 = s.require_pos()
        s.br.poll(4, poll4, 1000, 10_000_000)
        time.sleep(1.0)
        s.br.poll_stop(4, poll4)
        d = (s.require_pos() - p0) / AXIS_PER_REV
        out.append(dict(case="other_id_traffic", rpm=100, dist_rev=d, run_ms=d / (100 / 60) * 1e3))
        s.safe_stop()
        # F5 長行程途中靜默 → 停在哪；之後恢復讀取（1 kHz 輪詢），會不會繼續走完
        s.zero()
        s.f5(5 * AXIS_PER_REV, 300, 240, label="hb2:F5")
        _keepalive(s, 0.4)
        p_last = s.require_pos()
        time.sleep(1.0)
        p_stop = s.require_pos()
        with Rec(s) as r:
            time.sleep(1.5)
        out.append(dict(case="f5_resume", target_rev=5, last_read_rev=p_last / AXIS_PER_REV,
                        stopped_rev=p_stop / AXIS_PER_REV, after_reads_rev=s.require_pos() / AXIS_PER_REV,
                        status=s.run_status()))
    finally:
        s.safe_stop()
        set_98(s, 0)
        s.enable(True)
    return r.cap, {"ms": ms, "results": out}


def reenable_emi(s: Servo):
    """bus error 是否來自「重新致能的瞬間」：觸發 → 設不同電流 → 0x3D；另以 F3 0→1 對照（不經保護）。
    韌體 A 行帶板上時戳，可與指令/位置對齊。"""
    with Rec(s) as r:
        for ma in (20, 1000, 3000, 3000):
            _stuck(s, (10, 30.0))
            _run_until_trip(s, 120, 2.0, f"em:{ma}:go")
            s.set_current(ma)
            release(s, f"em:{ma}:release")
            watch(s, 0.5)
        set_9d(s, False)
        s.set_current(RUN_MA)
        for k in range(3):
            s.send(0xF3, 0, label=f"em:F3off:{k}")
            time.sleep(0.4)
            s.send(0xF3, 1, label=f"em:F3on:{k}")
            watch(s, 0.6)
    return r.cap, {"currents": [20, 1000, 3000, 3000], "f3_cycles": 3}


def disabled_bus(s: Servo, listen: float = 5.0, poll: float = 15.0):
    """bus error 叢發（同 ID 撞幀，~17 個/次）只在失能/待重新致能時出現？
    各狀態：先完全靜默監聽（看馬達會不會主動發幀），再 1 kHz 輪詢。"""
    pf = s.frame(0x31)
    s.br.capture()  # the frames go to br.cap until end_capture
    for state in (1, 0):
        s.send(0xF3, state, label=f"db:F3:{state}")
        time.sleep(0.3)
        s.br.send(s.id, s.frame(0x3A), f"db:listen:{state}", expect=True)  # 標記段落起點
        time.sleep(listen)
        s.br.send(s.id, s.frame(0x3A), f"db:poll:{state}", expect=True)
        s.br.poll(s.id, pf, 1000, 10_000_000)
        time.sleep(poll)
        s.br.poll_stop(s.id, pf)
        time.sleep(0.1)
    s.send(0xF3, 1, label="db:F3:1:end")
    time.sleep(0.2)
    return s.br.end_capture(), {"listen_s": listen, "poll_s": poll}


def burst_hunt(s: Servo, seg: float = 20.0):
    """重現撞幀叢發：1 kHz 輪詢下 (a) FD 1 圈來回 60 RPM、(b) F6 30 RPM 連續、(c) 靜止致能。
    韌體 A 行帶上次送出/收到時刻，判斷是誰在誰的回覆期間發送。"""
    with Rec(s) as r:
        s.send(0x3A, label="bh:fd")
        end = time.time() + seg
        k = 1
        while time.time() < end:
            s.fd(k * 3200, 60, 0, label="bh:fd:move")
            time.sleep(1.15)
            k = -k
        s.safe_stop()
        s.send(0x3A, label="bh:f6")
        s.speed(30, 240, label="bh:f6:go")
        time.sleep(seg)
        s.speed_stop(240)
        time.sleep(0.5)
        s.send(0x3A, label="bh:idle")
        time.sleep(seg)
        s.send(0x3A, label="bh:end")
    return r.cap, {"seg_s": seg}


def backlog(s: Servo, inject: int = 5, nq: int = 30):
    """回覆延遲的「積壓」假說：馬達依序、每 1 ms tick 回一個請求；輪詢中多塞 k 個請求
    → 之後每個回覆都晚 ~k ms 且不會自己消化（ping-pong 收到任何回覆就補一幀）。停輪詢後應歸零。"""
    def lat(tag):
        for _ in range(nq):
            s.query(0x32)
            time.sleep(0.03)
        s.send(0x3A, label=f"bl:{tag}:end")

    with Rec(s) as r:
        s.send(0x3A, label="bl:base")
        lat("base")
        for _ in range(inject):  # 不等回覆直接塞（T），製造 k 個積壓
            s.br.send(s.id, s.frame(0x30), "bl:inject", expect=False)
        time.sleep(0.05)
        s.send(0x3A, label="bl:after_inject")
        lat("after_inject")
    time.sleep(0.3)  # 無流量 → 積壓應消化
    with Rec(s) as r2:
        s.send(0x3A, label="bl:after_pause")
        lat("after_pause")
    r.cap.frames += r2.cap.frames
    r.cap.sends += r2.cap.sends
    r.cap.timeouts += r2.cap.timeouts
    r.cap.errors += r2.cap.errors
    return r.cap, {"inject": inject, "nq": nq}


def drain_check(s: Servo, nq: int = 30):
    """韌體修正驗證（逾時 20 ms + 逾時後等安靜 3 ms）：重放修正前會造成積壓的序列
    （輪詢中 0x9D 寫入 ×6、觸發 + 0x3D 解除 ×2），前後量 0x32 回覆延遲、數 bus error。"""
    def lat(tag):
        s.send(0x3A, label=f"dc:{tag}")
        for _ in range(nq):
            s.query(0x32)
            time.sleep(0.03)

    with Rec(s) as r:
        lat("base")
        for _ in range(3):
            set_9d(s, True, 10, 30.0)
            set_9d(s, False)
        lat("after_9d")
        for _ in range(2):
            _stuck(s, (10, 30.0))
            _run_until_trip(s, 120, 2.0, "dc:go")
            release(s, "dc:release")
        set_9d(s, False)
        s.set_current(RUN_MA)
        lat("after_release")
    return r.cap, {"nq": nq}


def err39_decay(s: Servo, hold: float = 6.0):
    """0x39 靜止時以 τ≈3 s 衰減的來源：Kp 死區（~0.2°）留下的殘差由 Ki 慢慢積掉？Ki=0 時應不衰減。
    F6 300 RPM 1 s 後停 → 靜止 hold 秒內每 50 ms 讀 0x39（位置由 1 kHz 輪詢）。"""
    with Rec(s) as r:
        try:
            for ki in (10, 0, 10, 0):
                s.safe_stop()
                s.set_pid(0x96, 1024, ki, 0, 0)
                s.speed(300, 240, label=f"ed:ki{ki}:go")
                time.sleep(1.0)
                s.speed_stop(240)
                time.sleep(0.4)
                s.send(0x3A, label=f"ed:ki{ki}:hold")
                end = time.time() + hold
                while time.time() < end:
                    s.err()
                    time.sleep(0.05)
        finally:
            s.set_pid(0x96, 1024, 10, 0, 0)
    return r.cap, {"ki": [10, 0, 10, 0], "hold_s": hold}
