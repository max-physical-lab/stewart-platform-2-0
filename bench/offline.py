"""Unavailable bridge placeholder: the local UI stays up while no USB device is present."""
from .bridge import Bridge


class OfflineBridge(Bridge):
    imu = None
    imu_seen = 0.0
    pwm_ack = None
    tainted = False

    def __init__(self, reason: str):
        self.error = reason

    def close(self):
        pass

    def __getattr__(self, _name):
        raise ConnectionError(self.error)
