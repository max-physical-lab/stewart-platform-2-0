"""A daemon thread for work the live session must not wait on, below the live threads' QoS class (macOS: the session thread and the server's loop
are user-interactive, hwc.serve.qos; a thread inherits its creator's class, so it asks for the default one first). The stream's wall
(host/safety/wallgate.py) and the planner (host/safety/certify.py) run on these: their numba kernels hold no GIL (space/nbjit.py), so on a loaded
machine the live twin keeps its share of the cores, as the child processes' default class gave it."""

from __future__ import annotations

import threading
from collections.abc import Callable

from hwc.serve.qos import set_class

DEFAULT = 0x15  # QOS_CLASS_DEFAULT (the platform QoS header), below the live threads' 0x21


def start(target: Callable[[], None], name: str) -> threading.Thread:
    """`target` on a new daemon thread named `name`, at the default QoS class."""

    def run() -> None:
        set_class(DEFAULT)
        target()

    t = threading.Thread(target=run, name=name, daemon=True)
    t.start()
    return t
