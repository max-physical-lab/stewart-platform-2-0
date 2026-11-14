"""Position-derived output-shaft kinematics using the bridge's own timestamps."""
from __future__ import annotations


class Kinematics:
    def __init__(self, counts_per_turn: float, ratio: float, max_gap_s: float = 0.5):
        self.scale = 360.0 / (counts_per_turn * ratio)
        self.max_gap_us = max_gap_s * 1e6
        self.position = None
        self.velocity = None

    def reset(self):
        self.position = self.velocity = None

    def sample(self, board_us: int, counts: int) -> tuple[float | None, float | None]:
        prev = self.position
        self.position = (board_us, counts)
        if prev is None:
            return None, None
        dt = board_us - prev[0]
        if dt <= 0 or dt > self.max_gap_us:
            self.velocity = None
            return None, None
        velocity = (counts - prev[1]) * self.scale / (dt / 1e6)
        mid = (board_us + prev[0]) / 2
        last = self.velocity
        self.velocity = (mid, velocity)
        acceleration = None if last is None or mid <= last[0] else (velocity - last[1]) / ((mid - last[0]) / 1e6)
        return velocity, acceleration
