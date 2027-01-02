"""Every thread a hub (SIM or REAL), its emulator or the camera daemon starts runs at priority 37 (macOS), not only the server's loop and the tick: a SIM hub
left at the default class was starved by felix's builds (2027-01-02: its emulator ran 0.3-0.6x real time and a dragged plate trailed by 160-240 ms; raised,
0.65x and 110 ms). The REAL hub's motion is carried by sp2-daemon's real-time threads, which are above all of these.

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

Out of reach are the threads that `threading` did not start: macOS's camera threads set their own priority (55 to 58 in camd). The queue OpenCV
takes the camera's frames on names no class, so it stays at 31; camd's own capture queue is made with a class (vision/avsource.py).

The camera daemon's grab thread and its ball detector go further (`interactive`): at 37 they decay as they run and wait behind window programs at 46 and
47, so frames hole under other programs' load (#2149). They ask for user-interactive — 46 in camd, where the process has an application's role, and 37
below launchd — and what they got is read back and said in the log when it is below 37, as `install` does for the hub's class. Nothing else is raised:
the hub's threads and the daemon stay ahead of the board detector and the picture and video writers, which keep 37. The capture queue takes the
camera's frames at user-interactive too (vision/avsource.py).

`install()` hooks `threading.setprofile`: the first event of every thread started afterwards puts it in the class and removes the hook. A thread that wants less
(host/base/lowthread.py asks for the default class on purpose) sets it afterwards and keeps it. Call it before the first thread starts; a thread that already runs is left at its class and named in the log (`threadqos_late`). A no-op elsewhere."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading

from hwc.ops import jsonlog
from hwc.serve.qos import LIVE_ENV, USER_INTERACTIVE, set_class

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
    return priority_of(threading.current_thread())


def priority_of(thread: threading.Thread) -> int | None:
    """`thread`'s priority as `priority` reads it; None elsewhere, for a thread not started, or where it cannot be read."""
    if sys.platform != "darwin" or thread.ident is None:
        return None
    lib = ctypes.CDLL("/usr/lib/libSystem.dylib")
    info, n = (ctypes.c_int32 * INFO_WORDS)(), ctypes.c_uint32(INFO_WORDS)
    me = lib.pthread_mach_thread_np(ctypes.c_void_p(thread.ident))
    return None if lib.thread_info(me, THREAD_EXTENDED_INFO, info, ctypes.byref(n)) else info[PRIORITY_AT]


def interactive() -> bool:
    """Put the calling thread in the user-interactive class (camd's grab thread and ball detector, #2149). False elsewhere.
    Whether it runs at `PRIORITY` or better is read back; below it is said in the log, as `install` says it for the hub's
    class — a class that was asked for says nothing about the priority it gave."""
    if sys.platform != "darwin":
        return False
    took = set_class(USER_INTERACTIVE)
    got = priority()
    if got is None or got < PRIORITY:
        why = (
            f"this thread runs at priority {got}, not {PRIORITY} (user-interactive asked, class {took}): "
            "its frames come late under other programs' load on this Mac"
        )
        jsonlog.event(log, logging.WARNING, "threadqos_interactive", why)
    return got is not None and got >= PRIORITY


def raised() -> bool:
    """Whether the calling thread is in the raised class: sp2-daemon, which no hook here reaches, is started to go with it (hwc/motor/conn.py)."""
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


def install() -> list[str]:
    """The calling thread (the server's loop) and every thread `threading` starts from now on take the class when they begin, and the children that ask
    (`hwc.serve.qos.follow_parent`: the emulator). Returns the names of the threads already running (other than the main one):
    they are not covered, and say so in the log."""
    os.environ[LIVE_ENV] = "1"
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
