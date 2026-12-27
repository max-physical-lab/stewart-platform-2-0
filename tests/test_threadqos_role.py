"""What `threadqos.install` asks macOS for and what it says when it did not get it, on any machine: Mach and the class call are stood in for, so a Linux
run judges the lines too. What macOS does with it is tests/test_thread_qos.py's (macOS only)."""

import ctypes
import logging
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from core import threadqos

ROLE = (
    "role",
    "mach_task_self_",
    1,
    7,
    1,
)  # Mach's task_policy header: TASK_CATEGORY_POLICY, TASK_DEFAULT_APPLICATION, one integer
HOOK_NEW_THREADS = threading.setprofile  # (the real one: `mac` puts its own in the module's place)


@pytest.fixture
def mac(monkeypatch):
    """A Mac that gives a thread 37 once its process has the role and it has asked for user-initiated, 31 before; a thread that asked for
    user-interactive gets `ui_best`. `asked`: in order. `rc`: the role's answer; `best`: the most user-initiated gives; `unread`: thread_info's
    own failure."""
    m = SimpleNamespace(asked=[], rc=0, best=37, ui_best=46, unread=0, platform="darwin", setprofile=sys.setprofile)

    def task_policy_set(task, flavor, role, count):
        m.asked.append(("role", task, flavor, role.at.value, count))
        return m.rc

    def thread_info(thread, flavor, info, count):
        raised = ROLE in m.asked and ("class", 0x19) in m.asked
        info[10] = m.ui_best if ("class", 0x21) in m.asked else m.best if raised else 31
        return m.unread or (0 if (thread, flavor, count.at.value) == (42, 5, 28) else 4)

    lib = SimpleNamespace(
        task_policy_set=task_policy_set,
        thread_info=thread_info,
        pthread_mach_thread_np=lambda _: 42,
        qos_class_self=lambda: 0x19,  # (the class a camd thread has when it asks: the hub's)
    )
    word = SimpleNamespace(in_dll=lambda _, name: name)
    fake = SimpleNamespace(
        CDLL=lambda _: lib,
        c_int=ctypes.c_int,
        c_int32=ctypes.c_int32,
        c_uint32=ctypes.c_uint32,
        c_void_p=ctypes.c_void_p,
        c_uint=word,
        byref=lambda x: SimpleNamespace(at=x),
    )
    monkeypatch.setattr(threadqos, "ctypes", fake)
    monkeypatch.setattr(threadqos, "sys", m)
    monkeypatch.setattr(threadqos, "set_class", lambda c: m.asked.append(("class", c)) or True)
    monkeypatch.setattr(threading, "setprofile", lambda f: m.asked.append(("hook", f)))
    return m


def _said(caplog, m, kind="real") -> list[logging.LogRecord]:
    with caplog.at_level(logging.INFO, logger=threadqos.log.name):
        threadqos.install(kind)
    return [r for r in caplog.records if "priority" in r.getMessage()]


def test_a_real_process_gets_the_role_the_class_and_the_hook_and_says_nothing(mac, caplog):
    assert _said(caplog, mac) == []
    assert (
        sorted(a[0] for a in mac.asked) == ["class", "hook", "role"]
        and ROLE in mac.asked
        and ("class", 0x19) in mac.asked
    )


@pytest.mark.parametrize("kind", ["emu", "sim"])
def test_another_kind_asks_for_nothing(mac, caplog, kind):
    assert _said(caplog, mac, kind) == [] and mac.asked == []


def test_another_system_is_asked_for_nothing(mac, caplog):
    mac.platform = "linux"
    assert _said(caplog, mac) == [] and mac.asked == [] and threadqos.priority() is None


@pytest.mark.parametrize(
    "rc, best, unread, words",
    [
        (4, 31, 0, ("priority 31", "task_policy_set 4")),
        (0, 31, 0, ("priority 31", "task_policy_set 0")),
        (0, 37, 5, ("priority None",)),
    ],
)
def test_a_priority_that_is_too_low_or_unread_is_one_warning_whatever_macos_answered(
    mac, caplog, rc, best, unread, words
):
    """An answer of 0 is no proof (#1928 trusted one)."""
    mac.rc, mac.best, mac.unread = rc, best, unread
    said = _said(caplog, mac)
    assert len(said) == 1 and said[0].levelno == logging.WARNING, said
    assert all(w in said[0].getMessage() for w in words) and "Start it again" in said[0].getMessage()
    assert any(a[0] == "hook" for a in mac.asked)


def test_a_refused_role_that_does_no_harm_says_nothing(mac, caplog):
    """A hub below launchd has 37 with or without it."""
    mac.rc = 4
    assert _said(caplog, mac) == []


def test_interactive_asks_user_interactive_and_says_nothing_when_it_got_it(mac, caplog):
    """#2149: camd's grab thread and ball detector ask for user-interactive (0x21); at 46, as camd gives it, no warning."""
    assert threadqos.interactive()
    assert mac.asked == [("class", 0x21)]
    assert [r for r in caplog.records if "priority" in r.getMessage()] == []


@pytest.mark.parametrize("ui_best, unread, word", [(31, 0, "priority 31"), (46, 5, "priority None")])
def test_interactive_below_37_or_unread_is_one_warning(mac, caplog, ui_best, unread, word):
    """As `install` judges the hub's class: what was got is read back, and too low (or unread) is said once."""
    mac.ui_best, mac.unread = ui_best, unread
    with caplog.at_level(logging.INFO, logger=threadqos.log.name):
        assert not threadqos.interactive()
    said = [r for r in caplog.records if "priority" in r.getMessage()]
    assert len(said) == 1 and said[0].levelno == logging.WARNING
    assert (
        word in said[0].getMessage() and "not 37" in said[0].getMessage() and "user-interactive" in said[0].getMessage()
    )


def test_interactive_off_mac_asks_for_nothing(mac):
    mac.platform = "linux"
    assert not threadqos.interactive() and mac.asked == []


def test_the_hook_raises_a_thread_once_as_it_begins(mac, monkeypatch):
    threadqos.install("real")
    (hook,) = [a[1] for a in mac.asked if a[0] == "hook"]
    asked = []
    monkeypatch.setattr(threadqos, "set_class", lambda c: asked.append((threading.current_thread().name, c)))
    HOOK_NEW_THREADS(hook)
    try:
        t = threading.Thread(target=lambda: [len("x") for _ in range(3)], name="new")
        t.start()
        t.join()
    finally:
        HOOK_NEW_THREADS(None)
    assert asked == [("new", 0x19)]


def test_the_grab_and_the_detector_take_user_interactive(monkeypatch):
    """#2149: judged outside macOS by what the threads ask for. Camd's grab thread takes the user-interactive class when
    it starts, and so does the ball head's reading thread when it is made user-interactive."""
    from typing import cast

    from hw.camera import Camera
    from tests.camd_fakes import FakeSrc
    from vision import camd
    from vision.detect import Detector, DetectorSpec
    from vision.sensor import VisionSensor

    asked: list[str] = []
    monkeypatch.setattr(threadqos, "interactive", lambda: asked.append(threading.current_thread().name) or True)

    def until_asked(n: int) -> None:
        deadline = time.monotonic() + 5.0
        while len(asked) < n and time.monotonic() < deadline:
            time.sleep(0.01)

    d = camd.Camd(lambda _p: FakeSrc(), camd.Target())
    sensor = None
    try:
        until_asked(1)  # (the grab thread asks first)
        cam = cast(Camera, SimpleNamespace(f=100.0, cx=0.0, cy=0.0))  # (the detector reads only f, cx, cy)
        sensor = VisionSensor(FakeSrc(), cam, Detector(DetectorSpec(), 100.0, (0.0, 0.0)), user_interactive=True)
        until_asked(2)
    finally:
        d.gen += 1  # (a deliberate close, not a camera death)
        d.src.close()
        if sensor is not None:
            sensor.stop()
    assert asked == ["grab", "vision"]
