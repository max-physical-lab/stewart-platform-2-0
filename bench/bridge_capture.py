"""One test's raw record from the bridge (bench/bridge.py fills it): every frame received, every frame sent with the board's send time."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field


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
