"""The readiness push's failure path: a stderr that cannot be written, a hostile exception, the streak's notice and its print.

Companion of tests/test_readiness_push.py (the document and its revisions); the stand-ins are tests/readiness_fixtures.py."""

import random
import string
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from host.served import readypush, realframe
from tests.livestub import double_live
from host.session import modegate
from tests.readiness_fixtures import readiness_live, readiness_session, state_tree  # noqa: F401 (state_tree is autouse)


class _BrokenStderr:
    """A stderr that cannot be written (full disk, closed pipe): every write raises."""

    def write(self, _s: str) -> int:
        raise OSError(28, "No space left on device")

    def flush(self) -> None:
        raise OSError(28, "No space left on device")


def test_a_stderr_that_cannot_be_written_never_escapes_the_push(monkeypatch):
    """BLOCK 1: the print is part of the failure path and must not raise: push returns, and the frame loop lives (no frame failure)."""
    monkeypatch.setattr(sys, "stderr", _BrokenStderr())

    def boom(readiness_live, _revs):
        raise RuntimeError("the document broke")

    monkeypatch.setattr(modegate, "report", boom)
    live = readiness_live(readiness_session("on"))
    live.ready.push(live, [].append)  # must not raise


def test_the_frame_loop_survives_a_stderr_that_cannot_be_written(monkeypatch):
    monkeypatch.setattr(sys, "stderr", _BrokenStderr())
    monkeypatch.setattr(realframe, "frame", lambda readiness_live: {"type": "frame"})
    monkeypatch.setattr(modegate, "report", lambda readiness_live, _revs: (_ for _ in ()).throw(RuntimeError("broke")))
    out: list[dict] = []
    live: Any = double_live(out.append, body={"_die": lambda self, why: out.append({"type": "fatal", "why": why})})
    live.gate = SimpleNamespace(watched=True)
    live.session = readiness_session("on")
    live.spec, live.rig_kind, live.stage_max = SimpleNamespace(kind="real"), "platform", "S1"
    thread = threading.Thread(target=live.frames_body, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while sum(m["type"] == "frame" for m in out) < 10 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert thread.is_alive()
    finally:
        live.stop_loops()
        thread.join(5)
    kinds = [m["type"] for m in out]
    assert "fatal" not in kinds and not [m for m in out if m["type"] == "error" and not m["message"].startswith("readiness")], kinds
    assert kinds.count("frame") >= 10, kinds


def test_fail_succeed_fail_prints_once_per_shape_per_live(monkeypatch, caplog):
    """A shape is printed once for the live's life: a success in between ends the streak, but not the print (bounded stderr)."""
    state = {"boom": True}
    live = readiness_live(readiness_session("on"))

    def report(readiness_live, _revs):
        if state["boom"]:
            raise RuntimeError("the document broke")
        return {"rev": 1, "kind": "real", "rig": "platform", "modes": {}}

    monkeypatch.setattr(modegate, "report", report)
    live.ready.push(live, [].append)  # A
    live.ready.push(live, [].append)  # A again: once
    state["boom"] = False
    live.ready.push(live, [].append)  # success
    state["boom"] = True
    live.ready.push(live, [].append)  # A after a success: printed again
    assert caplog.text.count("readiness: RuntimeError: the document broke") == 1


def test_a_varying_message_prints_once_and_is_capped(monkeypatch, caplog):
    """A failure whose text changes every call (numbers) prints once per distinct shape, and a long text is capped."""
    counter = {"n": 0}

    def report(readiness_live, _revs):
        counter["n"] += 1
        raise RuntimeError(f"leg {counter['n']} at {counter['n'] * 0.5} deg " + "x" * 400)

    monkeypatch.setattr(modegate, "report", report)
    live = readiness_live(readiness_session("on"))
    for _ in range(20):
        live.ready.push(live, [].append)
    err = [r.getMessage() for r in caplog.records]  # (the messages: caplog.text adds its own level and location prefix)
    assert len(err) == 1, err
    assert len(err[0]) <= readypush.MSG_MAX


def test_a_persistent_failure_tells_the_pages_once_after_a_streak(monkeypatch):
    """After READY_FAILS consecutive failures the pages get one error message (the Balance lock may be stale); not one per frame."""

    def boom(readiness_live, _revs):
        raise RuntimeError("the document broke")

    monkeypatch.setattr(modegate, "report", boom)
    out: list[dict] = []
    live = readiness_live(readiness_session("on"))
    for _ in range(readypush.READY_FAILS + 15):
        live.ready.push(live, out.append)
    errors = [m for m in out if m["type"] == "error"]
    assert len(errors) == 1 and "readiness" in errors[0]["message"], out


class _Stderr:
    """A stderr whose write raises `exc` (a full disk, a closed pipe, a stream that breaks in any way)."""

    def __init__(self, exc: BaseException) -> None:
        self.exc = exc

    def write(self, _s: str) -> int:
        raise self.exc

    def flush(self) -> None:
        raise self.exc


@pytest.mark.parametrize("exc", [RuntimeError("stream broke"), RecursionError("too deep"), OSError(28, "full")])
def test_any_stderr_failure_never_escapes_the_push(exc, monkeypatch):
    """BLOCK 1: the print may raise any Exception; push returns, and the frame loop lives."""
    monkeypatch.setattr(sys, "stderr", _Stderr(exc))

    def boom(readiness_live, _revs):
        raise RuntimeError("the document broke")

    monkeypatch.setattr(modegate, "report", boom)
    live = readiness_live(readiness_session("on"))
    live.ready.push(live, [].append)  # must not raise


class _Hostile(Exception):
    """An exception whose text cannot be made: __str__ and __repr__ both raise."""

    def __str__(self) -> str:
        raise RuntimeError("no text")

    def __repr__(self) -> str:
        raise RuntimeError("no repr")


@pytest.mark.parametrize("where", ["report", "out"])
def test_a_hostile_exception_never_escapes_the_push(where, monkeypatch):
    """BLOCK 2: an exception whose text cannot be made (raising __str__, __repr__) is a failure like any other: push returns."""
    live = readiness_live(readiness_session("on"))
    if where == "report":

        def boom(readiness_live, _revs):
            raise _Hostile()

        monkeypatch.setattr(modegate, "report", boom)
        live.ready.push(live, [].append)
    else:

        def emit(_m: dict) -> None:
            raise _Hostile()

        live.ready.push(live, emit)


def test_a_hostile_exception_in_the_frame_loop_does_not_kill_the_session(monkeypatch):
    monkeypatch.setattr(realframe, "frame", lambda readiness_live: {"type": "frame"})

    def boom(readiness_live, _revs):
        raise _Hostile()

    monkeypatch.setattr(modegate, "report", boom)
    out: list[dict] = []
    live: Any = double_live(out.append, body={"_die": lambda self, why: out.append({"type": "fatal", "why": why})})
    live.gate = SimpleNamespace(watched=True)
    live.session = readiness_session("on")
    live.spec, live.rig_kind, live.stage_max = SimpleNamespace(kind="real"), "platform", "S1"
    thread = threading.Thread(target=live.frames_body, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while sum(m["type"] == "frame" for m in out) < 10 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert thread.is_alive()
    finally:
        live.stop_loops()
        thread.join(5)
    assert not any(m["type"] == "fatal" for m in out)


def test_the_streak_notice_is_retried_until_the_emit_takes_it(monkeypatch):
    """NIT: the notice is marked told only once the emit took it: an emit that fails at the streak's mark is tried again."""

    def boom(readiness_live, _revs):
        raise RuntimeError("the document broke")

    monkeypatch.setattr(modegate, "report", boom)
    state = {"emit_ok": False}
    out: list[dict] = []

    def emit(m: dict) -> None:
        if m["type"] == "error" and not state["emit_ok"]:
            raise RuntimeError("emit broke")
        out.append(m)

    live = readiness_live(readiness_session("on"))
    for _ in range(readypush.READY_FAILS + 2):
        live.ready.push(live, emit)  # the notice's emit fails at the mark
    assert not out
    state["emit_ok"] = True
    live.ready.push(live, emit)  # the next failure in the streak sends it
    errors = [m for m in out if m["type"] == "error"]
    assert len(errors) == 1
    live.ready.push(live, emit)
    assert len([m for m in out if m["type"] == "error"]) == 1  # once per streak


def test_the_notice_keeps_its_suffix_under_the_cap(monkeypatch):
    """NIT: a long failure text is cut before the suffix, so the suffix is kept and the whole text is capped."""

    def boom(readiness_live, _revs):
        raise RuntimeError("x" * 500)

    monkeypatch.setattr(modegate, "report", boom)
    out: list[dict] = []
    live = readiness_live(readiness_session("on"))
    for _ in range(readypush.READY_FAILS):
        live.ready.push(live, out.append)
    text = [m for m in out if m["type"] == "error"][0]["message"]
    assert len(text) <= readypush.MSG_MAX and text.endswith("Balance may show its last state)")


@pytest.mark.parametrize("exc", [RuntimeError("x"), RecursionError("x"), OSError(28, "full")])
def test_say_drops_any_stderr_failure(exc, monkeypatch):
    monkeypatch.setattr(sys, "stderr", _Stderr(exc))
    readypush.say("readiness: x")  # BLOCK 1 direct: must not raise


def test_a_hostile_exception_is_named_by_type(monkeypatch, caplog):
    live = readiness_live(readiness_session("on"))
    monkeypatch.setattr(modegate, "report", lambda _l, _r: (_ for _ in ()).throw(_Hostile()))
    live.ready.push(live, [].append)  # BLOCK 2 effect: printed, not dropped
    assert "readiness: _Hostile: (no text)" in caplog.text


def test_a_bug_in_the_failure_path_is_counted_printed_and_told(monkeypatch, caplog):
    """BLOCK 1: an AttributeError injected into _failed is not swallowed: one stderr line, counted each frame, the pages told at READY_FAILS."""
    live = readiness_live(readiness_session("on"))
    monkeypatch.setattr(modegate, "report", lambda _l, _r: (_ for _ in ()).throw(RuntimeError("the document broke")))

    class _BuggyFailure(readypush.ReadyPush):  # the failure path itself raises (a bug in _failed)
        def _failed(self, _e, _out):
            raise AttributeError("injected bug")

    live.ready = _BuggyFailure()
    out: list[dict] = []
    for _ in range(readypush.READY_FAILS - 1):
        live.ready.push(live, out.append)
    assert not out, "no notice before READY_FAILS"
    live.ready.push(live, out.append)
    assert live.ready.fails == readypush.READY_FAILS
    assert [m["type"] for m in out] == ["error"] and "AttributeError: injected bug" in out[0]["message"]
    for _ in range(40):
        live.ready.push(live, out.append)
    assert caplog.text.count("readiness: AttributeError: injected bug") == 1, "printed once per shape"
    assert len(out) == 1, "told once per streak"


class _FmtStr(str):
    """A str whose __format__ raises: an f-string over it would fail."""

    def __format__(self, _spec: str) -> str:
        raise RuntimeError("no format")


class _FmtHostile(Exception):
    """A __str__ that returns the hostile str subclass."""

    def __str__(self) -> str:
        return _FmtStr("detail")


class _StrNotStr(Exception):
    """A __str__ that returns no str at all (str() raises TypeError)."""

    def __str__(self) -> str:
        return 42  # type: ignore[return-value]  # a fault-injected __str__ that returns a non-str (the test's point)


@pytest.mark.parametrize(("exc", "line"), [(_FmtHostile(), "readiness: _FmtHostile: detail"), (_StrNotStr(), "readiness: _StrNotStr: (no text)")])
def test_a_text_that_cannot_be_formatted_is_still_printed_and_told(exc, line, monkeypatch, caplog):
    """BLOCK 2: _text is guarded whole: a str subclass whose __format__ raises, or a __str__ returning no str, is printed and told."""
    live = readiness_live(readiness_session("on"))
    monkeypatch.setattr(modegate, "report", lambda _l, _r: (_ for _ in ()).throw(exc))
    out: list[dict] = []
    for _ in range(readypush.READY_FAILS):
        live.ready.push(live, out.append)
    assert line in caplog.text
    assert live.ready.fails == readypush.READY_FAILS and out[-1]["type"] == "error" and out[-1]["message"].startswith(line)


@pytest.mark.parametrize("texts", ["letters", "alternating"])
def test_stderr_is_bounded_whatever_the_text_does(texts, monkeypatch, caplog):
    """BLOCK 1: 2000 frames whose letters vary, or two messages alternating: at most SHAPES_MAX lines (alternating: one per message)."""
    rng = random.Random(0)
    calls = iter(range(10**6))

    def report(readiness_live, _revs):
        k = next(calls)
        msg = "".join(rng.choice(string.ascii_lowercase) for _ in range(12)) if texts == "letters" else ("alpha" if k % 2 else "beta")
        raise RuntimeError(msg)

    live = readiness_live(readiness_session("on"))
    monkeypatch.setattr(modegate, "report", report)
    out: list[dict] = []
    for _ in range(2000):
        live.ready.push(live, out.append)
    lines = caplog.text.splitlines()
    assert len(lines) <= readypush.SHAPES_MAX, len(lines)
    if texts == "alternating":
        assert len(lines) == 2
    assert live.ready.fails == 2000
    assert len([m for m in out if m["type"] == "error"]) == 1, "told once per streak"


def test_no_stderr_means_no_print_not_a_print_to_stdout(monkeypatch, capsys):
    """Final: with sys.stderr None the failure is not printed (print(file=None) would go to stdout)."""
    monkeypatch.setattr(sys, "stderr", None)
    readypush.say("readiness: x")
    assert capsys.readouterr().out == ""


def test_the_last_resort_fallback_cannot_raise_and_the_frames_go_on(monkeypatch, caplog):
    """Final: a failure path broken twice (_failed and _print raising) still returns, with the fixed line on stderr."""
    live = readiness_live(readiness_session("on"))
    monkeypatch.setattr(modegate, "report", lambda _l, _r: (_ for _ in ()).throw(RuntimeError("x")))

    class _BrokenTwice(readypush.ReadyPush):  # the failure path and its print both raise
        def _failed(self, *_a):
            raise AttributeError("bug")

        def _print(self, *_a):
            raise AttributeError("bug2")

    live.ready = _BrokenTwice()
    live.ready.push(live, [].append)  # must not raise
    assert "readiness: (no text)" in caplog.text
