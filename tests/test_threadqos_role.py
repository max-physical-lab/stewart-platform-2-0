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
    """A Mac that gives a thread 37 once its process has the role and it has asked for the class, 31 before. `asked`: in order. `rc`: the role's
    answer; `best`: the most it gives; `unread`: thread_info's own failure. `policy_rc`/`rt_best`: a time constraint's answer and the priority it gives."""
    m = SimpleNamespace(
        asked=[], rc=0, best=37, unread=0, policy_rc=0, rt_best=97, platform="darwin", setprofile=sys.setprofile
    )

    def task_policy_set(task, flavor, role, count):
        m.asked.append(("role", task, flavor, role.at.value, count))
        return m.rc

    def thread_policy_set(thread, flavor, policy, count):
        m.asked.append(
            (
                "policy",
                thread,
                flavor,
                policy.at.period,
                policy.at.computation,
                policy.at.constraint,
                policy.at.preemptible,
                count,
            )
        )
        return m.policy_rc

    def mach_timebase_info(info):
        info.at.numer, info.at.denom = 125, 3  # (Apple silicon's ratio)
        return 0

    def thread_info(thread, flavor, info, count):
        constrained = any(a[0] == "policy" for a in m.asked)
        raised = ROLE in m.asked and ("class", 0x19) in m.asked
        info[10] = m.rt_best if constrained else m.best if raised else 31
        return m.unread or (0 if (thread, flavor, count.at.value) == (42, 5, 28) else 4)

    lib = SimpleNamespace(
        task_policy_set=task_policy_set,
        thread_policy_set=thread_policy_set,
        mach_timebase_info=mach_timebase_info,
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


def test_realtime_asks_one_frame_period_as_a_time_constraint_and_says_nothing(mac, caplog):
    """#2149: at 120 frames a second the period and the constraint are 8.33 ms (200000 mach units at 125/3) and the computation half of it,
    entered at the user-interactive class as sp2-daemon's control thread is (rtcore's os_rt.rs), preemptible so an earlier
    deadline (rt-tick's) runs ahead of it."""
    assert threadqos.realtime(120.0)
    assert ("class", 0x21) in mac.asked
    assert ("policy", 42, 2, 200000, 100000, 200000, 1, 4) in mac.asked
    assert [a for a in mac.asked if a[0] == "class"] == [("class", 0x21)]  # (kept: it was given)
    assert [r for r in caplog.records if "priority" in r.getMessage()] == []


def test_realtime_below_the_real_time_band_is_one_warning_and_the_old_class_back(mac, caplog):
    mac.rt_best = 46
    with caplog.at_level(logging.INFO, logger=threadqos.log.name):
        assert not threadqos.realtime(120.0)
    said = [r for r in caplog.records if "priority" in r.getMessage()]
    assert len(said) == 1 and said[0].levelno == logging.WARNING
    assert "runs at priority 46, not 97" in said[0].getMessage() and "period 8.33 ms" in said[0].getMessage()
    assert [a for a in mac.asked if a[0] == "class"] == [("class", 0x21), ("class", 0x19)]


def test_a_refused_constraint_is_a_warning_and_the_old_class_back_even_at_priority_97(mac, caplog):
    """`thread_policy_set` refused it: the priority reading 97 is no proof the constraint was given (#2149 tq4)."""
    mac.policy_rc = 4
    with caplog.at_level(logging.INFO, logger=threadqos.log.name):
        assert not threadqos.realtime(120.0)
    said = [r for r in caplog.records if "priority" in r.getMessage()]
    assert len(said) == 1 and said[0].levelno == logging.WARNING
    assert "runs at priority 97, not 97" in said[0].getMessage() and "thread_policy_set 4" in said[0].getMessage()
    assert [a for a in mac.asked if a[0] == "class"] == [("class", 0x21), ("class", 0x19)]


def test_a_rate_that_is_no_rate_is_said_and_asks_for_nothing(mac, caplog):
    with caplog.at_level(logging.INFO, logger=threadqos.log.name):
        assert not threadqos.realtime(float("nan")) and not threadqos.realtime(0.0)
    said = [r for r in caplog.records if "is not a rate" in r.getMessage()]
    assert len(said) == 2 and all(r.levelno == logging.WARNING for r in said)
    assert mac.asked == []


def test_realtime_off_mac_and_without_a_rate_asks_for_nothing(mac):
    assert not threadqos.realtime(0.0) and mac.asked == []
    mac.platform = "linux"
    assert not threadqos.realtime(120.0) and mac.asked == []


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


def test_the_grab_and_the_detector_ask_the_constraint_at_the_cameras_rate(monkeypatch):
    """#2149 (F6/camd1): judged outside macOS by what the threads ask for. Camd's grab thread and the ball head's
    reading thread each ask at their camera's rate — at 120 fps, not the 30 of the fake camera the QoS test ran on,
    where a grab asking 30.0 passed everything."""
    from typing import cast

    from hw.camera import Camera
    from tests.camd_fakes import FakeSrc
    from vision import camd
    from vision.detect import Detector, DetectorSpec
    from vision.sensor import VisionSensor

    asked: list[float] = []
    monkeypatch.setattr(threadqos, "realtime", lambda fps: asked.append(fps) or True)

    def src120() -> FakeSrc:
        s = FakeSrc()
        s.info = dict(s.info, fps=120.0)
        return s

    def until_asked(n: int) -> None:
        deadline = time.monotonic() + 5.0
        while len(asked) < n and time.monotonic() < deadline:
            time.sleep(0.01)

    d = camd.Camd(lambda _p: src120(), camd.Target())
    sensor = None
    try:
        until_asked(1)  # (the grab thread asks first, at its source's rate)
        cam = cast(Camera, SimpleNamespace(f=100.0, cx=0.0, cy=0.0))  # (the detector reads only f, cx, cy)
        sensor = VisionSensor(src120(), cam, Detector(DetectorSpec(), 100.0, (0.0, 0.0)), realtime=True)
        until_asked(2)
    finally:
        d.gen += 1  # (a deliberate close, not a camera death)
        d.src.close()
        if sensor is not None:
            sensor.stop()
    assert asked == [120.0, 120.0]
