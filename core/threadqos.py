"""Every thread a REAL hub or its camera daemon starts runs at priority 37 (macOS), not only the server's loop and the tick; a SIM hub's stay at the default
class, below the REAL hub's (one static rule by the machine kind, no switching at run time: felix runs both, and in a board window the SIM hub and its emulator
had competed with the REAL hub at the same class, Agent3's snapshot 12-15).

A Python thread does not inherit its creator's class: all of the hub's 31 other threads ran at base priority 31 (the default class) beside the loop's 37 and
the tick's 97 (felix 12-15, `ps -M` of the REAL hub; measured again by `QOSINH` of 12-15: a thread made after `qos.interactive()` reads 0x15). Under felix's other
work (jobs, suites at the default class) a thread that holds the GIL is queued for a core with them, and whoever waits for the GIL waits for that: the link reader
stood 469 ms behind the frames thread's solve (#1111, 12-14 link log `thread_stall`; the experiment with the holder at 37 cut the >100 ms tail to 0). Raising the
holders is the fix; a hub is one process, so the one place that knows them all is thread start. The camera daemon (vision/camd.py) feeds the balance loop and starves
the same way: on a felix throttled by its heat, at the default class, its detector took up to 846 ms a frame beside the background jobs (#1928).

The camera daemon is started from Terminal (the camera's permission is Terminal's), and macOS gives a process an application started the class of a
default thread whatever its threads ask for, until the process has an application's role (XNU's source, task_policy: "Apps that don't have an
application role get USER_INTERACTIVE and USER_INITIATED squashed to LEGACY"): with the hook in, camd's own threads still ran at 31 on felix (#1971).
`install` gives it that role. The class is user-initiated: priority 37 whoever started the process. User-interactive is 37 only below launchd, and 46 in
camd, where the board detector and the picture writer would then go before the hub that drives the machine. A class that was asked for says nothing
about the priority it gave, so `install` reads that back and says in the log when it is too low; camd's /status shows it.

Out of reach are the threads that `threading` did not start: macOS's camera threads set their own priority (55 to 58 in camd), and the queue OpenCV
takes the camera's frames on names no class, so it stays at 31.

`install(kind)` hooks `threading.setprofile`: the first event of every thread started afterwards puts it in the class and removes the hook. A thread that wants less
(host/base/lowthread.py asks for the default class on purpose) sets it afterwards and keeps it. Call it before the first thread starts; a thread that already runs is left at its class and named in the log (`threadqos_late`). A no-op elsewhere."""

from __future__ import annotations

import ctypes
import logging
import sys
import threading

from hwc.ops import jsonlog
from hwc.serve.qos import set_class

log = logging.getLogger(__name__)

TASK_CATEGORY_POLICY, TASK_DEFAULT_APPLICATION = 1, 7  # (Mach's task_policy header)
THREAD_EXTENDED_INFO, INFO_WORDS, PRIORITY_AT = 5, 28, 10  # (Mach's thread_info header; pth_priority)
USER_INITIATED = 0x19  # QOS_CLASS_USER_INITIATED (macOS's QoS header)
PRIORITY = 37  # what that class is scheduled at; a default thread's is 31


def _first_event(frame, event, arg) -> None:
    sys.setprofile(None)  # (once: the call below is itself a call event)
    set_class(USER_INITIATED)


def priority() -> int | None:
    """The priority macOS schedules the calling thread at (`ps -M` shows it); None elsewhere, or where it cannot be read."""
    if sys.platform != "darwin":
        return None
    lib = ctypes.CDLL("/usr/lib/libSystem.dylib")
    info, n = (ctypes.c_int32 * INFO_WORDS)(), ctypes.c_uint32(INFO_WORDS)
    me = lib.pthread_mach_thread_np(ctypes.c_void_p(threading.get_ident()))
    return None if lib.thread_info(me, THREAD_EXTENDED_INFO, info, ctypes.byref(n)) else info[PRIORITY_AT]


def raised() -> bool:
    """Whether the calling thread is in the raised class: sp2-daemon, which no hook here reaches, is started to go with it (host/rtclient/conn.py)."""
    return sys.platform == "darwin" and ctypes.CDLL("/usr/lib/libSystem.dylib").qos_class_self() == USER_INITIATED


def _raise() -> None:
    """The process gets an application's role, so that its threads get the class they ask for, and the calling thread asks. What it got is read back."""
    lib = ctypes.CDLL("/usr/lib/libSystem.dylib")
    role, me = ctypes.c_int(TASK_DEFAULT_APPLICATION), ctypes.c_uint.in_dll(lib, "mach_task_self_")
    rc = lib.task_policy_set(me, TASK_CATEGORY_POLICY, ctypes.byref(role), 1)
    took = set_class(USER_INITIATED)
    if (got := priority()) is None or got < PRIORITY:
        why = (
            f"this process's threads run at priority {got}, not {PRIORITY}: under other programs' load on this Mac its camera frames and its "
            f"answers come late. Start it again; if this line comes again, macOS refuses it (task_policy_set {rc}, class {took})"
        )
        jsonlog.event(log, logging.WARNING, "threadqos_priority", why)


def install(kind: str) -> list[str]:
    """`kind` is the machine's (host/session/machsel.py KINDS). For `real`, the calling thread (the server's loop) and every thread `threading` starts from now on
    take the class when they begin; any other kind changes nothing. Returns the names of the threads already running (other than the main one):
    they are not covered, and say so in the log."""
    if kind != "real":
        return []
    late = [t.name for t in threading.enumerate() if t is not threading.main_thread()]
    if sys.platform == "darwin":
        _raise()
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
