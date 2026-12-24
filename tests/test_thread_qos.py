"""Every thread a REAL hub or the camera daemon starts is user-interactive unless it asks for less; a SIM hub's stay at the default class (core/threadqos.py; #1111: a GIL holder at the default class stalls the link reader).
The class a thread asked for is not yet the priority it gets: in a process an application started, macOS takes the class back (#1971)."""

import ctypes
import json
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from hwc.serve.qos import set_class

from core import threadqos
from host.base import lowthread
from tests.allowance import allowed
from tests.camd_fakes import LiveSrc
from tests.test_camd_uds import subscribe
from vision import camd, camd_http

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="QoS classes are macOS's")
pytestmark = [pytestmark, allowed(premise="QoS classes are macOS's: this host is not darwin")]


ROOT = Path(__file__).resolve().parents[1]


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


def test_after_install_threads_and_pool_workers_are_interactive_a_low_one_keeps_its_class_and_a_running_one_is_named(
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
    assert got == {"before": 0x15, "sim": 0x15, "main": 0x21, "thread": 0x21, "low": 0x15, "pool": 0x21}


# Prints the priority the kernel schedules a thread at (Mach's thread_info header: THREAD_EXTENDED_INFO's pth_priority): the main one and a new one,
# before and after the hook of argv[1].
PRIORITIES = """
import ctypes, sys, threading
from core import threadqos

lib, got = ctypes.CDLL("/usr/lib/libSystem.dylib"), []

def priority():
    info, n = (ctypes.c_int32 * 28)(), ctypes.c_uint32(28)
    assert lib.thread_info(lib.mach_thread_self(), 5, info, ctypes.byref(n)) == 0
    got.append(info[10])

def both():
    priority()
    t = threading.Thread(target=priority)
    t.start()
    t.join()

both()
threadqos.install(sys.argv[1])
both()
print(*got)
"""


@pytest.mark.parametrize("kind, after", [("real", 46), ("emu", 31)])
def test_the_class_holds_in_a_process_an_application_started(kind, after):
    """#1971, REAL 12-25: camd is started from Terminal (the camera's permission), and all its threads ran at the default priority, 31, with the
    hook in. `taskpolicy -a` runs a program as an application; what that one starts is what Terminal starts."""
    child = [sys.executable, "-c", PRIORITIES, kind]
    parent = [sys.executable, "-c", "import subprocess, sys; sys.exit(subprocess.run(sys.argv[1:]).returncode)", *child]
    run = subprocess.run(["taskpolicy", "-a", *parent], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert run.stdout.split() == ["31", "31", str(after), str(after)], run.stderr


def test_a_role_macos_refuses_is_in_the_log(monkeypatch, caplog):
    monkeypatch.setattr(threadqos, "TASK_DEFAULT_APPLICATION", 0)  # (TASK_UNSPECIFIED: no process may take it)
    main = _mine()
    try:
        with caplog.at_level("WARNING"):
            threadqos.install("real")
    finally:
        set_class(main)
        threading.setprofile(None)
    assert "task_policy_set gave 4" in caplog.text


def test_every_thread_of_camd_is_interactive(monkeypatch):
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
        s, rd = subscribe(str(state / "run" / "camd.sock"))
        while "k" not in json.loads(rd.readline()):  # (up to a frame: the detector's thread runs)
            pass
        threads = {t.name: t for t in threading.enumerate() if t not in before or t is threading.current_thread()}
        got.update({name: _class(t) for name, t in threads.items()})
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
    names = {"MainThread", "grab", "work", "png", "watch", "uds-serve", "uds", "vision"}
    assert got == dict.fromkeys(names, 0x21)
