"""Every thread the hub starts is user-interactive unless it asks for less (host/base/threadqos.py; #1111: a GIL holder at the default class stalls the link reader)."""

import ctypes
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from host.base import lowthread, threadqos

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="QoS classes are macOS's")


def _mine() -> int:
    lib, cls = ctypes.CDLL("libSystem.B.dylib"), ctypes.c_int()
    lib.pthread_self.restype = ctypes.c_void_p
    lib.pthread_get_qos_class_np(ctypes.c_void_p(lib.pthread_self()), ctypes.byref(cls), None)
    return cls.value


def _go(f) -> threading.Thread:
    t = threading.Thread(target=f)
    t.start()
    return t


def test_after_install_threads_and_pool_workers_are_interactive_a_low_one_keeps_its_class_and_a_running_one_is_named(caplog):
    got, stop = {}, threading.Event()
    early = threading.Thread(target=stop.wait, name="before-the-hook")
    early.start()

    def run(key, start):
        start(lambda: got.__setitem__(key, _mine())).join()

    run("before", _go)  # (the premise: a Python thread does not inherit its creator's class)
    try:
        with caplog.at_level("WARNING"):
            assert "before-the-hook" in threadqos.install() and "before-the-hook" in caplog.text
        run("thread", _go)
        run("low", lambda f: lowthread.start(f, "low"))
        with ThreadPoolExecutor(1) as ex:
            got["pool"] = ex.submit(_mine).result()
    finally:
        threading.setprofile(None)
        stop.set()
        early.join()
    assert got == {"before": 0x15, "thread": 0x21, "low": 0x15, "pool": 0x21}
