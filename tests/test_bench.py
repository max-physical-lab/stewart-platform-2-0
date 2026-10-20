"""bench/ 的純邏輯：協議編碼與步階指標（不碰硬體）。"""
import numpy as np

from bench.bridge import Bridge
from bench.metrics import CPR, DEG, step_metrics
from bench.servo import Servo, i24, signed


class _NullBridge(Bridge):
    def __init__(self):  # no serial port
        self.sent: list[tuple[int, bytes, str, bool]] = []

    def send(self, cid: int, data: bytes, label: str = "", expect: bool = False):
        self.sent.append((cid, data, label, expect))

    def query(self, cid: int, data: bytes, code: int, timeout: float = 0.05, label: str | None = None):
        self.send(cid, data, label or "", True)
        return None


def test_frame_crc_matches_manual():
    # 手冊：CRC = (CAN_ID + 所有 data bytes) & 0xFF；實機 ID 3 讀 0x3A → 3A 3D
    s = Servo(_NullBridge(), 3)
    assert s.frame(0x3A) == bytes([0x3A, 0x3D])
    # 實機擷取幀（interrupt 測試：F5 去 +5 圈）：f5012cf0014000 56
    assert s.frame(0xF5, 0x01, 0x2C, 0xF0, 0x01, 0x40, 0x00) == bytes.fromhex("f5012cf001400056")


def test_int24_roundtrip_and_sign():
    for v in (0, 1, -1, 0x4000, -0x4000, 8388607, -8388607):
        assert signed(i24(v)) == v


def test_speed_direction_bit_is_cw_positive():
    br = _NullBridge()
    s = Servo(br, 3)
    s.speed(300, 240)
    s.speed(-300, 240)
    assert br.sent[0][1][1] & 0x80 and not br.sent[1][1][1] & 0x80


def test_step_metrics_on_synthetic_second_order():
    t = np.arange(0, 0.3, 0.001)
    wn, zeta, target = 300.0, 0.3, 10 * DEG
    wd = wn * np.sqrt(1 - zeta ** 2)
    y = target * (1 - np.exp(-zeta * wn * t) * (np.cos(wd * t) + zeta / np.sqrt(1 - zeta ** 2) * np.sin(wd * t)))
    r = step_metrics(t, y, 0.0, target)
    assert r is not None
    expected_os = 100 * np.exp(-zeta * np.pi / np.sqrt(1 - zeta ** 2))
    assert abs(r["overshoot_pct"] - expected_os) < 1.0
    assert abs(r["final_err_deg"]) < 0.01
    assert r["settle_0p5deg_ms"] > 0
    assert CPR == 16384


def test_replying_commands_use_q_motion_stays_silent():
    # no-ack 只靜音運動指令；F3 等會回覆 → 必須走 Q（否則回覆與輪詢同 ID 相撞）
    br = _NullBridge()
    s = Servo(br, 3)
    s.speed(100, 240)
    s.send(0xF3, 1)
    s.send(0x92)
    assert [x[3] for x in br.sent] == [False, True, True]


def test_fit_trip_recovers_threshold_scale_and_window_unit():
    from bench.metrics3 import SPEED_GAIN, fit_trip
    K, u, c = 36000.0, 0.020, 0.015
    rows = [(r, w, e, e / (K * r / 60 * SPEED_GAIN) + u * w + c)
            for r, w, e in [(60, 1, 3500), (60, 1, 28000), (120, 10, 778), (120, 66, 778), (30, 20, 14000)]]
    f = fit_trip(rows)
    assert abs(f["K"] - K) < 1 and abs(f["unit_s"] - u) < 1e-6 and abs(f["offset_s"] - c) < 1e-6


def test_service_table_pairs_query_latency_and_counts_replies():
    from bench.metrics4 import service_table
    # k=2 次靜音幀後查詢：回覆在查詢後 2.9 ms；own_reply k=1：一個 0x30 回覆
    d = {"sends": [(1000, "f60000f9", "sv:own_silent:2:x"), (1100, "f60000f9", "sv:own_silent:2:x"),
                   (1200, "3235", "sv:own_silent:2"), (40000, "3033", "sv:own_reply:1:x"), (40100, "3235", "sv:own_reply:1")],
         "frames": [(4100, 3, "32000035"), (40700, 3, "300000000000000033"), (41700, 3, "32000035")],
         "errors": []}
    t = service_table(d)
    assert abs(t[("own_silent", 2)]["lat_ms"][0] - 2.9) < 1e-9 and t[("own_silent", 2)]["replies30"] == [0]
    assert t[("own_reply", 1)]["replies30"] == [1] and abs(t[("own_reply", 1)]["lat_ms"][0] - 1.6) < 1e-9


def test_require_pos_raises_on_a_dropped_reply_instead_of_handing_back_none():
    # pos() is None after 3 unanswered 0x31 queries; the run's arithmetic on it must stop with a name
    import pytest

    s = Servo(_NullBridge(), 3)
    assert s.pos() is None
    with pytest.raises(ConnectionError, match="servo 3"):
        s.require_pos()
