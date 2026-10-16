"""bench/ 的純邏輯：協議編碼與步階指標（不碰硬體）。"""
import numpy as np

from bench.metrics import CPR, DEG, step_metrics
from bench.servo import Servo, i24, signed


class _NullBridge:
    def __init__(self):
        self.sent = []

    def send(self, cid, data, label=""):
        self.sent.append((cid, data, label))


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
    expected_os = 100 * np.exp(-zeta * np.pi / np.sqrt(1 - zeta ** 2))
    assert abs(r["overshoot_pct"] - expected_os) < 1.0
    assert abs(r["final_err_deg"]) < 0.01
    assert r["settle_0p5deg_ms"] > 0
    assert CPR == 16384
