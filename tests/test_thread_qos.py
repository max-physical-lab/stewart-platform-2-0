"""Every thread a REAL hub or the camera daemon starts is user-initiated unless it asks for less; a SIM hub's stay at the default class (core/threadqos.py; #1111: a GIL holder at the default class stalls the link reader).
Of sp2-daemon's threads, those that carry motion or a Stop are real-time or go with the hub that starts it (rtcore's os_rt.rs, #1990).
The class a thread asked for is not yet the priority it gets: in a process an application started, macOS takes the class back (#1971)."""

import ctypes
import errno
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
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
PRIO_DARWIN_ROLE, ROLE_UI = 6, 2  # (there too; an application's role, which threadqos takes for a hub)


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
        h = d.health()
        assert h["priority"] == threadqos.priority() is not None
        tp = h["thread_priorities"]  # (every grab and vision thread by name, each judged below)
        for name in ("grab", "vision"):
            # (given: the time constraint replaces the class reading with 0 and the priority is in the real-time band;
            # refused: back at the hub's class — never left at user-interactive, which a class-only check cannot tell apart)
            assert tp[name] and all(p is not None for p in tp[name]), tp
            assert _class(threads[name]) == 0x19 or all(p >= 97 for p in tp[name]), tp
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
    # with them in hand, and the detector would wait for it. grab and vision enter at user-interactive before their time constraint (#2149);
    # work, the picture writer and the rest stay user-initiated, at the hub's class and not above it.)
    names = {"MainThread", "grab", "work", "png", "watch", "uds-serve", "uds", "vision", "ball-seconds"}
    want = dict.fromkeys(names - {"grab", "vision"}, 0x19)
    assert {n: got[n] for n in want} == want
    assert got["grab"] in (0, 0x19) and got["vision"] in (
        0,
        0x19,
    )  # (given reads 0; refused is restored to the hub's class)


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


@contextmanager
def _daemon(program: Path, tmp_path: Path):
    """The pid of `program`, started as the hub starts sp2-daemon. Nobody answers at the board's end: the daemon's threads run without one."""
    board, device = os.openpty()
    proc = RtDaemonProcess(program, os.ttyname(device), built.rig_path(), raw_base=tmp_path / "log.raw")
    try:
        yield proc.proc.pid
    finally:
        proc.close()
        os.close(board)
        os.close(device)


@pytest.fixture
def as_hub():
    """Puts the test's thread in the class the server's loop of a hub of that kind has; afterwards it is as it was."""
    main = _mine()
    yield threadqos.install
    set_class(main)
    threading.setprofile(None)


def _let_up(pid: int) -> None:
    """Takes process `pid` out of what it has from where the test was started: the background band (a job queued behind the bench is put there again
    and again) and the 31 no thread gets past in an application's process. One that launchd's jobs started has no such ceiling, and no role to take."""
    os.setpriority(PRIO_DARWIN_PROCESS, pid, 0)
    try:
        os.setpriority(PRIO_DARWIN_ROLE, pid, ROLE_UI)
    except OSError as e:
        if e.errno != errno.ENOTSUP:
            raise


@pytest.mark.parametrize("kind, hub", [("real", threadqos.PRIORITY), ("emu", 31)])
def test_the_daemons_threads_that_carry_motion_or_a_stop_go_with_the_hub_that_starts_it(tmp_path, as_hub, kind, hub):
    """#1990: the IPC thread (`main`: the pose targets, a Stop) stayed at the default class below a REAL hub's and waited for a core behind felix's
    jobs: REAL's plate followed targets up to 124 ms old (12-25), a dry run beside busy loops up to 481 ms, and at 37 none over 15 ms beside the
    same loops. `sig-watch` writes the stop of a shutdown; `link-watch` tells how long the others stood still. The raw log gives way to them. A SIM
    hub's daemon stays below a REAL hub, as that hub does."""
    want = {
        "main": hub,
        "sig-watch": hub,
        "link-watch": hub,
        "serial-io": 97,
        "rt-tick": 97,
        "raw-log": 31,
        "raw-seal": 31,
    }
    as_hub(kind)
    with _daemon(sp2_daemon_binary(), tmp_path) as pid:
        until = time.monotonic() + 5.0  # (each thread asks for its class when it starts)
        while (got := _priorities(pid)) != want and time.monotonic() < until:
            _let_up(pid)
            time.sleep(0.02)
    assert got == want


def test_a_thread_of_the_daemon_that_does_not_get_its_class_says_so(tmp_path, as_hub, capfd):
    """An accepted class says nothing about the priority it gave (#1971): in the background band every thread runs at 4, a real-time one too."""
    held_back = tmp_path / "sp2-daemon"
    held_back.write_text(f'#!/bin/sh\nexec taskpolicy -b "{sp2_daemon_binary()}" "$@"\n')
    held_back.chmod(0o755)
    want = {"ipc-bridge": 37, "sig-watch": 37, "link-watch": 37, "serial-io": 97, "rt-tick": 97}
    said = []

    def all_told():
        said.append(capfd.readouterr().err)
        return "".join(said).count(" runs at priority ") >= len(want)

    as_hub("real")
    with _daemon(held_back, tmp_path):
        assert holds_within(all_told), said
    lines = re.findall(r"sp2-daemon (\S+): .* runs at priority (\d+), not (\d+) \(continuing without", "".join(said))
    assert sorted(lines) == sorted((name, "4", str(asked)) for name, asked in want.items())
