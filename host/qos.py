"""The live machine's threads ahead of batch work (macOS): the session thread
(host/clock.py) and the server's loop (host/server.py) ask for the
user-interactive QoS class, scheduling priority 47 against 31 for an ordinary
process. felix runs every session's suites and studies next to the user's
live twin; at load 180 on its 8 cores the twin fell from 1.6× to 0.85× real
time. A no-op elsewhere, or where the call is refused."""

from __future__ import annotations

import ctypes
import sys

USER_INTERACTIVE = 0x21  # QOS_CLASS_USER_INTERACTIVE (sys/qos.h)


def set_class(cls: int) -> bool:
    """Put the calling thread in QoS class `cls`; whether it took."""
    if sys.platform != "darwin":
        return False
    try:
        lib = ctypes.CDLL("/usr/lib/libSystem.dylib")
        return lib.pthread_set_qos_class_self_np(cls, 0) == 0
    except (OSError, AttributeError):
        return False


def interactive() -> bool:
    """Put the calling thread in the user-interactive class; whether it took."""
    return set_class(USER_INTERACTIVE)
