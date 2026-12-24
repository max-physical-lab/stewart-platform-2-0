"""Every thread a REAL hub or its camera daemon starts runs in the user-interactive QoS class (macOS), not only the server's loop and the tick; a SIM hub's stay at the default
class, below the REAL hub's (one static rule by the machine kind, no switching at run time: felix runs both, and in a board window the SIM hub and its emulator
had competed with the REAL hub at the same class, Agent3's snapshot 12-15).

A Python thread does not inherit its creator's class: all of the hub's 31 other threads ran at base priority 31 (the default class) beside the loop's 37 and
the tick's 97 (felix 12-15, `ps -M` of the REAL hub; measured again by `QOSINH` of 12-15: a thread made after `qos.interactive()` reads 0x15). Under felix's other
work (jobs, suites at the default class) a thread that holds the GIL is queued for a core with them, and whoever waits for the GIL waits for that: the link reader
stood 469 ms behind the frames thread's solve (#1111, 12-14 link log `thread_stall`; the experiment with the holder at 37 cut the >100 ms tail to 0). Raising the
holders is the fix; a hub is one process, so the one place that knows them all is thread start. The camera daemon (vision/camd.py) feeds the balance loop and starves
the same way: on a felix throttled by its heat, at the default class, its detector took up to 846 ms a frame beside the background jobs (#1928).

`install(kind)` hooks `threading.setprofile`: the first event of every thread started afterwards puts it in the class and removes the hook. A thread that wants less
(host/base/lowthread.py asks for the default class on purpose) sets it afterwards and keeps it. Call it before the first thread starts; a thread that already runs is left at its class and named in the log (`threadqos_late`). A no-op elsewhere."""

from __future__ import annotations

import logging
import sys
import threading

from hwc.ops import jsonlog
from hwc.serve import qos

log = logging.getLogger(__name__)


def _first_event(frame, event, arg) -> None:
    sys.setprofile(None)  # (once: the call below is itself a call event)
    qos.interactive()


def install(kind: str) -> list[str]:
    """`kind` is the machine's (host/session/machsel.py KINDS). For `real`, the calling thread (the server's loop) and every thread `threading` starts from now on
    take the user-interactive class when they begin; any other kind changes nothing. Returns the names of the threads already running (other than the main one):
    they are not covered, and say so in the log."""
    if kind != "real":
        return []
    qos.interactive()
    late = [t.name for t in threading.enumerate() if t is not threading.main_thread()]
    if sys.platform == "darwin":
        threading.setprofile(_first_event)
        if late:
            jsonlog.event(
                log,
                logging.WARNING,
                "threadqos_late",
                f"threads started before the QoS hook stay at the default class: {', '.join(late)}",
                threads=late,
            )
    return late
