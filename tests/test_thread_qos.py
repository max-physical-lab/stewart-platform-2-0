"""Every thread a REAL hub or the camera daemon starts is user-initiated unless it asks for less; a SIM hub's stay at the default class (core/threadqos.py; #1111: a GIL holder at the default class stalls the link reader).
Of sp2-daemon's threads, those that carry motion or a Stop are real-time or go with the hub's (rtcore's os_rt.rs, #1990).
The class a thread asked for is not yet the priority it gets: in a process an application started, macOS takes the class back (#1971)."""

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from hwc.serve.qos import set_class

from core import threadqos
from host.base import lowthread
from host.rtclient.conn import RtDaemonProcess
from tests import built
from tests.allowance import allowed
from tests.camd_fakes import LiveSrc
from tests.rtstub import sp2_daemon_binary
from tests.test_camd_uds import subscribe
from tests.waiting import holds_within
from vision import camd, camd_http

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="QoS classes are macOS's")
pytestmark = [pytestmark, allowed(premise="QoS classes are macOS's: this host is not darwin")]


ROOT = Path(__file__).resolve().parents[1]
PRIO_DARWIN_PROCESS = 4  # (setpriority's, in macOS's own header; 0 takes the process out of the background band)


def _class(t: threading.Thread) -> int:
    lib, cls = ctypes.CDLL("libSystem.B.dylib"), ctypes.c_int()
    lib.pthread_get_qos_class_np(ctypes.c_void_p(t.ident), ctypes.byref(cls), None)
    return cls.value


def _mine() -> int:
    return _class(threading.current_thread())


def _go(f) -> threading.Thread:
    t = threading.Thread(target=f)
    t.start()
    return t


def test_after_install_threads_and_pool_workers_are_raised_a_low_one_keeps_its_class_and_a_running_one_is_named(
    caplog,
):
    got, stop = {}, threading.Event()
    early = threading.Thread(target=stop.wait, name="before-the-hook")
    early.start()

    def run(key, start):
        start(lambda: got.__setitem__(key, _mine())).join()

    run("before", _go)  # (the premise: a Python thread does not inherit its creator's class)
    main = _mine()
    try:
        assert threadqos.install("emu") == [] and _mine() == main  # a SIM hub: nothing changes (the hook is not set)
        run("sim", _go)
        with caplog.at_level("WARNING"):
            assert "before-the-hook" in threadqos.install("real") and "before-the-hook" in caplog.text
        got["main"] = _mine()
        run("thread", _go)
        run("low", lambda f: lowthread.start(f, "low"))
        with ThreadPoolExecutor(1) as ex:
            got["pool"] = ex.submit(_mine).result()
    finally:
        set_class(main)
        threading.setprofile(None)
        stop.set()
        early.join()
    assert got == {"before": 0x15, "sim": 0x15, "main": 0x19, "thread": 0x19, "low": 0x15, "pool": 0x19}


# Prints the priority of the main thread and of a new one, before and after the hook of argv[1]; `refused`: with a role asked for that no process gets.
PRIORITIES = """
import sys, threading
from core import threadqos

got = []
if sys.argv[2] == "refused":
    threadqos.TASK_DEFAULT_APPLICATION = 0  # (TASK_UNSPECIFIED)

def both():
    got.append(threadqos.priority())
    t = threading.Thread(target=lambda: got.append(threadqos.priority()))
    t.start()
    t.join()

both()
threadqos.install(sys.argv[1])
both()
print(*got)
"""


@pytest.mark.parametrize(
    "kind, role, after, said",
    [
        ("real", "given", "37", None),
        ("real", "refused", "31", "run at priority 31, not 37"),
        ("emu", "given", "31", None),
    ],
)
def test_the_class_holds_in_a_process_an_application_started_or_the_log_says_it_does_not(kind, role, after, said):
    """#1971, REAL 12-25: camd is started from Terminal (the camera's permission), and its threads ran at the default priority, 31, with the hook
    in: a hub's, which launchd starts, at 37. `taskpolicy -a` runs a program as an application; what that one starts is what Terminal starts."""
    child = [sys.executable, "-c", PRIORITIES, kind, role]
    parent = [sys.executable, "-c", "import subprocess, sys; sys.exit(subprocess.run(sys.argv[1:]).returncode)", *child]
    # (it waits for the line: a job queued behind the bench runs in macOS's background band, 4 whatever is asked, and only a parent can take it out)
    go = ["sh", "-c", 'read -r _ && exec taskpolicy -a "$@"', "sh", *parent]
    pipe = subprocess.PIPE
    with subprocess.Popen(go, cwd=ROOT, text=True, stdin=pipe, stdout=pipe, stderr=pipe) as run:
        os.setpriority(PRIO_DARWIN_PROCESS, run.pid, 0)
        out, err = run.communicate("go\n", timeout=60)
    assert out.split() == ["31", "31", after, after], err
    assert (said in err) if said else ("priority" not in err), err


def test_every_thread_of_camd_is_raised(monkeypatch):
    """12-24, 22:33: felix throttled by its heat, camd at the default class shared the slow cores with the background jobs: the detector took
    up to 846 ms a frame and the balance went blind. camd's own main, on a fake camera, up to a frame told to a subscriber."""
    state = Path(tempfile.mkdtemp())  # short: the ball head's socket is in it (AF_UNIX paths are capped near 104 bytes)
    (state / "run").mkdir()
    monkeypatch.setenv("SP2_STATE_DIR", str(state))
    monkeypatch.setattr(LiveSrc, "info", LiveSrc.info | {"source": "fake"})
    monkeypatch.setattr(camd.uvc, "open_source", lambda *_: LiveSrc())
    monkeypatch.setattr(camd.camowner, "claim", lambda _: None)
    monkeypatch.setattr(camd, "configure", lambda: None)
    monkeypatch.setattr(camd.cv2, "setNumThreads", lambda n: None)
    monkeypatch.setattr(sys, "argv", ["camd"])
    before, main, got = set(threading.enumerate()), _mine(), {}

    def serve(d, bind, port):  # (main's last call)
        sock = state / "run" / "camd.sock"
        assert holds_within(sock.exists)  # (it is opened on a thread of its own)
        s, rd = subscribe(str(sock))
        while "k" not in json.loads(rd.readline()):  # (up to a frame: the detector's thread runs)
            pass
        threads = {t.name: t for t in threading.enumerate() if t not in before or t is threading.current_thread()}
        got.update({name: _class(t) for name, t in threads.items()})
        assert d.health()["priority"] == threadqos.priority() is not None
        rd.close()
        s.close()
        threads["uds"].join(5)  # (it puts the board profile back)
        d.gen += 1  # (a deliberate close, not a camera death)
        d.src.close()
        raise SystemExit

    monkeypatch.setattr(camd_http, "serve", serve)
    try:
        with pytest.raises(SystemExit):
            camd.main()
    finally:
        set_class(main)
        threading.setprofile(None)
    # ("ball-seconds" writes one line a second, but it takes the sensor's lock and the GIL for it: at a lower class it would wait for a core
    # with them in hand, and the detector would wait for it)
    names = {"MainThread", "grab", "work", "png", "watch", "uds-serve", "uds", "vision", "ball-seconds"}
    assert got == dict.fromkeys(names, 0x19)


class _ThreadInfo(ctypes.Structure):
    """What proc_pidinfo tells of one thread of another process (libproc's PROC_PIDTHREADINFO)."""

    _fields_ = [("times", ctypes.c_uint64 * 2), ("state", ctypes.c_int32 * 6)]
    _fields_ += [("priority", ctypes.c_int32), ("max_priority", ctypes.c_int32), ("name", ctypes.c_char * 64)]


def _priorities(pid: int) -> dict[str, int]:
    """The priority the kernel schedules each thread of `pid` at, by the thread's name."""
    lib, handles, got = ctypes.CDLL("/usr/lib/libproc.dylib"), (ctypes.c_uint64 * 64)(), {}
    n = lib.proc_pidinfo(pid, 6, ctypes.c_uint64(0), handles, ctypes.sizeof(handles)) // 8
    for handle in handles[:n]:
        info = _ThreadInfo()
        if lib.proc_pidinfo(pid, 5, ctypes.c_uint64(handle), ctypes.byref(info), ctypes.sizeof(info)):
            got[info.name.decode()] = info.priority
    return got


def test_the_daemons_threads_that_carry_motion_or_a_stop_do_not_wait_behind_the_machines_other_work(tmp_path):
    """#1990: at the default class the IPC thread (`main`: the pose targets, a Stop) waited for a core behind felix's jobs: REAL's plate followed
    targets up to 124 ms old (12-25), a dry run beside busy loops up to 481 ms; at the hub's class none over 15 ms beside the same loops.
    `sig-watch` writes the stop of a shutdown; `link-watch` tells how long the others stood still. The raw log gives way to them."""
    default, hub, real_time = 31, threadqos.PRIORITY, 97
    board, device = os.openpty()  # (nobody answers: the threads run without a board)
    proc = RtDaemonProcess(sp2_daemon_binary(), os.ttyname(device), built.rig_path(), raw_base=tmp_path / "log.raw")
    want = {"main": hub, "sig-watch": hub, "link-watch": hub, "serial-io": real_time, "rt-tick": real_time}
    want |= {"raw-log": default, "raw-seal": default}
    try:
        until = time.monotonic() + 5.0
        while (got := _priorities(proc.proc.pid)) != want and time.monotonic() < until:
            time.sleep(0.02)  # (each thread asks for its class when it starts)
        assert got == want, "31 for 37: in an application's shell no thread gets more; run this test through jobdesk"
    finally:
        proc.close()
        os.close(board)
        os.close(device)
