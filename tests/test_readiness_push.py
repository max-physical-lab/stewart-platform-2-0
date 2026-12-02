"""The readiness document on the pages' wire: what the live pushes, when, and that a fault in it never reaches the frames.

host/served/readypush.py (ReadyPush.push, called by the frame loop in host/served/reallive.py before each frame) sends
{type: readiness, rev, kind, rig, modes} only when the document's content changed for THIS live (modegate.Revisions). Pose-lost
text carries the camera's pose and its age, which change every frame: the document must not change with them (the reason stays
the same words; the frame's host.lost carries the numbers). Every fixture is a real snapshot over a session stand-in, so the
rules, not a patched document, decide."""

import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from host.served import readypush, reallive, realframe
from host.session import modegate

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "host/schema/page.schema.json").read_text())



@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    """An empty state tree: no calibration, no ladder evidence."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("SP2_CALIBRATION", raising=False)


def _session(power: str = "on", lost: str | None = None, camera: dict | None = None, sensor: Any = None) -> SimpleNamespace:
    """A session stand-in: what modegate.snapshot reads (its status, host, runner, ball, built twin)."""
    host = SimpleNamespace(lost=lost, lost_camera=camera, mode=None)
    return SimpleNamespace(host=host, runner=SimpleNamespace(sensor=sensor, failed=None), ball="golf", _twin=None,
                           status=lambda: SimpleNamespace(state=power))


def _live(session: Any, stage_max: str | None = "S1") -> Any:
    """A real machine's live (the attributes modegate.snapshot and ReadyPush read)."""
    return SimpleNamespace(spec=SimpleNamespace(kind="real"), rig_kind="platform", stage_max=stage_max, session=session,
                           ready=readypush.ReadyPush())


def _pose_lost(age: float, x: float) -> tuple[str, dict]:
    """host.lost and host.lost_camera as host/session/host.py writes them for a camera-seen, lost pose (the numbers move every frame)."""
    why = (f"the crank angles have no platform pose; the camera saw the plate at {x:.2f}, 4.12, 65.57 mm, 0.00, 0.00, 0.00 deg "
           f"({age:.2f} s ago), whose crank angles are approximately 1.00, 2.00 deg")
    return why, {"pose": [x, 4.12, 65.57, 0.0, 0.0, 0.0], "q_deg": [1.0, 2.0], "age": age}


def test_pose_lost_while_the_camera_moves_pushes_once_not_per_frame():
    """Finding 1: 300 frames of a moving camera and a lost pose push the readiness once: the content (the reason's words) is the same."""
    pushed: list[dict] = []
    live = _live(None)
    for i in range(300):
        why, cam = _pose_lost(age=i * 0.033, x=-15.0 + i * 0.01)
        live.session = _session("on", lost=why, camera=cam)
        live.ready.push(live, pushed.append)
    readiness = [m for m in pushed if m["type"] == "readiness"]
    assert len(readiness) <= 2, len(readiness)  # the first document, at most one more
    pose = next(x for x in readiness[-1]["modes"]["balance"]["missing"] if x["code"] == "pose")
    assert "no platform pose" in pose["why"] and "camera" in pose["why"]  # a useful reason still reaches the page


def test_a_reason_change_still_pushes_power_off_then_pose_lost():
    pushed: list[dict] = []
    live = _live(_session("off"))
    live.ready.push(live, pushed.append)
    why, cam = _pose_lost(age=1.0, x=0.0)
    live.session = _session("on", lost=why, camera=cam)
    live.ready.push(live, pushed.append)
    readiness = [m for m in pushed if m["type"] == "readiness"]
    assert len(readiness) == 2 and readiness[1]["rev"] > readiness[0]["rev"]
    assert [x["code"] for x in readiness[0]["modes"]["balance"]["missing"]][0] == "power"
    assert "pose" in [x["code"] for x in readiness[1]["modes"]["balance"]["missing"]]


def test_the_frame_loop_pushes_the_readiness_before_the_frame_that_shows_it(monkeypatch):
    """RealLive._frames: the readiness of a change goes out before the frame of the same slot (the page never sees the frame first), and
    nothing is sent between two changes."""
    state = {"power": "off"}
    monkeypatch.setattr(modegate, "snapshot", lambda _live: modegate.Snapshot(kind="real", rig="platform", power=state["power"],
                                                                              tilt_cap=2.4, planner=True, stage_max="S1", sig="abc"))
    monkeypatch.setattr(realframe, "frame", lambda _live: {"type": "frame"})
    out: list[dict] = []
    live: Any = object.__new__(reallive.RealLive)  # the loop's own attributes only (no session, no plant)
    live._stop, live._out, live.late_frames, live.ready = threading.Event(), out.append, 0, readypush.ReadyPush()
    live.gate = SimpleNamespace(watched=True)
    live.session = SimpleNamespace(runner=SimpleNamespace(failed=None))
    live._die = lambda why: out.append({"type": "fatal", "why": why})
    live.spec, live.rig_kind, live.stage_max = SimpleNamespace(kind="real"), "platform", "S1"
    thread = threading.Thread(target=live._frames, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while sum(m["type"] == "frame" for m in out) < 5 and time.monotonic() < deadline:
            time.sleep(0.01)
        state["power"] = "on"
        while sum(m["type"] == "readiness" for m in out) < 2 and time.monotonic() < deadline + 5:
            time.sleep(0.01)
    finally:
        live._stop.set()
        thread.join(5)
    kinds = [m["type"] for m in out]
    assert kinds.count("readiness") == 2, kinds  # the first document, then the change: none for the frames between
    assert kinds.index("readiness") < kinds.index("frame")
    second = [i for i, m in enumerate(out) if m["type"] == "readiness"][1]
    assert out[second + 1]["type"] == "frame"  # the change is followed by the frame it shows
    assert out[second]["modes"]["balance"]["ok"] is True and not any(m["type"] == "fatal" for m in out)


def test_a_broken_ladder_never_stops_frames_and_the_page_is_told_why(monkeypatch, tmp_path, capsys):
    """Finding 2: a ladder.json the host cannot read is a readiness refusal (code unreadable, the read error as the reason). The frames go
    on, nothing is fatal, and the message is printed once, not once per frame."""
    (tmp_path / "ladder.json").write_text("{not json")
    monkeypatch.setattr(realframe, "frame", lambda _live: {"type": "frame"})
    out: list[dict] = []
    session = _session("on", sensor=SimpleNamespace(fault=None, state="live"))  # a live camera: Balance is S2, which reads the ladder
    live: Any = object.__new__(reallive.RealLive)
    live._stop, live._out, live.late_frames, live.ready = threading.Event(), out.append, 0, readypush.ReadyPush()
    live.gate = SimpleNamespace(watched=True)
    live.session = session
    live.spec, live.rig_kind, live.stage_max = SimpleNamespace(kind="real"), "platform", "S2"
    live._die = lambda why: out.append({"type": "fatal", "why": why})
    thread = threading.Thread(target=live._frames, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while sum(m["type"] == "frame" for m in out) < 20 and time.monotonic() < deadline:
            time.sleep(0.01)
    finally:
        live._stop.set()
        thread.join(5)
    assert sum(m["type"] == "frame" for m in out) >= 20 and not any(m["type"] == "fatal" for m in out)
    readiness = [m for m in out if m["type"] == "readiness"]
    assert len(readiness) == 1
    balance = readiness[0]["modes"]["balance"]
    assert balance["ok"] is False and [x["code"] for x in balance["missing"]] == ["unreadable"]
    assert "ladder.json" in balance["missing"][0]["why"]  # the read error, named
    assert capsys.readouterr().err == ""  # a rule's read error is the document's words (unreadable), not a printed failure


def test_lives_keep_their_own_revisions():
    """Finding 6: two lives in one process (an emulator and the real machine) each push their own changes: alternating documents push
    only when a live's own content changes (the module-global revision made both spam)."""
    pushed_a: list[dict] = []
    pushed_b: list[dict] = []
    on, off = _session("on"), _session("off")
    a, b = _live(on), _live(off)
    for _ in range(3):
        a.ready.push(a, pushed_a.append)
        b.ready.push(b, pushed_b.append)
    assert len([m for m in pushed_a if m["type"] == "readiness"]) == 1
    assert len([m for m in pushed_b if m["type"] == "readiness"]) == 1


def test_revisions_move_once_per_content_under_threads():
    """Finding 6: a live's revision is stamped under its lock: threads repeating one content get one revision."""
    revs = modegate.Revisions()
    body = {"kind": "real", "rig": "platform", "modes": {}}
    got: list[int] = []
    threads = [threading.Thread(target=lambda: got.extend(revs.stamp(body) for _ in range(200))) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert set(got) == {1}


def test_the_document_revision_moves_with_its_content_only(monkeypatch):
    revs = modegate.Revisions()
    live = _live(_session("on"))
    a = modegate.report(live, revs)
    b = modegate.report(live, revs)
    assert a["rev"] == b["rev"]
    live.session = _session("off")
    c = modegate.report(live, revs)
    assert c["rev"] > b["rev"]
    assert set(c) == {"rev", "kind", "rig", "modes"}


def test_a_document_that_cannot_be_made_is_printed_once_and_never_blocks(monkeypatch, capsys):
    """ReadyPush.push: a failure building the document is printed once per distinct failure, sends nothing, and never raises (the frame goes on)."""
    def boom(_live, _revs):
        raise RuntimeError("the document broke")

    monkeypatch.setattr(modegate, "report", boom)
    out: list[dict] = []
    live = _live(_session("on"))
    for _ in range(3):
        live.ready.push(live, out.append)
    assert out == []
    assert capsys.readouterr().err.count("readiness: RuntimeError: the document broke") == 1


def test_the_pushed_document_matches_the_page_schema():
    """Finding 8: the pushed message is part of the page's contract (page.schema.json readiness_msg), as the hello's document is."""
    live = _live(_session("on"))
    pushed: list[dict] = []
    live.ready.push(live, pushed.append)
    msg = pushed[0]
    assert msg["type"] == "readiness"
    v = Draft202012Validator({"$defs": SCHEMA["$defs"], "$ref": "#/$defs/readiness_msg"})
    assert [e.message for e in v.iter_errors(msg)] == []
    assert json.loads(json.dumps(msg)) == msg  # plain JSON on the wire


@pytest.mark.parametrize("exc", [RuntimeError("emit broke"), TypeError("not serialisable")])
def test_an_out_that_raises_never_escapes_and_the_rev_is_resent(exc, capsys):
    """BLOCK 1: `out` (the emit) is inside the push's guard. A failure is printed once, the revision is not marked sent, and it is sent
    again on the next push that can emit."""
    live = _live(_session("on"))
    state = {"boom": True}
    got: list[dict] = []

    def out(m: dict) -> None:
        if state["boom"]:
            raise exc
        got.append(m)

    live.ready.push(live, out)  # must not raise
    live.ready.push(live, out)  # the same content, still failing: printed once
    assert got == []
    assert capsys.readouterr().err.count(f"readiness: {type(exc).__name__}: {exc}") == 1
    state["boom"] = False
    live.ready.push(live, out)  # not marked sent when out failed: the document goes out now
    assert [m["type"] for m in got] == ["readiness"]


def test_a_readiness_emit_that_raises_never_stops_the_frames(monkeypatch, capsys):
    """BLOCK 2: the frame loop survives an emit that raises for readiness: the thread lives, no fatal, no frame error, and the document
    is resent once the emit works again."""
    monkeypatch.setattr(realframe, "frame", lambda _live: {"type": "frame"})
    state = {"boom": True}
    out: list[dict] = []

    def emit(m: dict) -> None:
        if m["type"] == "readiness" and state["boom"]:
            raise RuntimeError("emit broke")
        out.append(m)

    live: Any = object.__new__(reallive.RealLive)
    live._stop, live._out, live.late_frames, live.ready = threading.Event(), emit, 0, readypush.ReadyPush()
    live.gate = SimpleNamespace(watched=True)
    live.session = _session("on")
    live.spec, live.rig_kind, live.stage_max = SimpleNamespace(kind="real"), "platform", "S1"
    live._die = lambda why: out.append({"type": "fatal", "why": why})
    thread = threading.Thread(target=live._frames, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while sum(m["type"] == "frame" for m in out) < 10 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert thread.is_alive(), "the frame thread died on a readiness emit"
        state["boom"] = False
        while not any(m["type"] == "readiness" for m in out) and time.monotonic() < deadline + 5:
            time.sleep(0.01)
    finally:
        live._stop.set()
        thread.join(5)
    kinds = [m["type"] for m in out]
    assert "fatal" not in kinds and not [m for m in out if m["type"] == "error" and not m["message"].startswith("readiness")], kinds
    assert kinds.count("readiness") == 1 and sum(k == "frame" for k in kinds) >= 10
    assert capsys.readouterr().err.count("readiness: RuntimeError: emit broke") == 1


class _BrokenStderr:
    """A stderr that cannot be written (full disk, closed pipe): every write raises."""

    def write(self, _s: str) -> int:
        raise OSError(28, "No space left on device")

    def flush(self) -> None:
        raise OSError(28, "No space left on device")


def test_a_stderr_that_cannot_be_written_never_escapes_the_push(monkeypatch):
    """BLOCK 1: the print is part of the failure path and must not raise: push returns, and the frame loop lives (no frame failure)."""
    monkeypatch.setattr(sys, "stderr", _BrokenStderr())

    def boom(_live, _revs):
        raise RuntimeError("the document broke")

    monkeypatch.setattr(modegate, "report", boom)
    live = _live(_session("on"))
    live.ready.push(live, [].append)  # must not raise


def test_the_frame_loop_survives_a_stderr_that_cannot_be_written(monkeypatch):
    monkeypatch.setattr(sys, "stderr", _BrokenStderr())
    monkeypatch.setattr(realframe, "frame", lambda _live: {"type": "frame"})
    monkeypatch.setattr(modegate, "report", lambda _live, _revs: (_ for _ in ()).throw(RuntimeError("broke")))
    out: list[dict] = []
    live: Any = object.__new__(reallive.RealLive)
    live._stop, live._out, live.late_frames, live.ready = threading.Event(), out.append, 0, readypush.ReadyPush()
    live.gate = SimpleNamespace(watched=True)
    live.session = _session("on")
    live.spec, live.rig_kind, live.stage_max = SimpleNamespace(kind="real"), "platform", "S1"
    live._die = lambda why: out.append({"type": "fatal", "why": why})
    thread = threading.Thread(target=live._frames, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while sum(m["type"] == "frame" for m in out) < 10 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert thread.is_alive()
    finally:
        live._stop.set()
        thread.join(5)
    kinds = [m["type"] for m in out]
    assert "fatal" not in kinds and not [m for m in out if m["type"] == "error" and not m["message"].startswith("readiness")], kinds
    assert kinds.count("frame") >= 10, kinds


def test_fail_succeed_fail_prints_twice(monkeypatch, capsys):
    """A failure is printed once while it persists; a success in between ends the streak, so the same failure again is printed again."""
    state = {"boom": True}
    live = _live(_session("on"))

    def report(_live, _revs):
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
    assert capsys.readouterr().err.count("readiness: RuntimeError: the document broke") == 2


def test_a_varying_message_prints_once_and_is_capped(monkeypatch, capsys):
    """A failure whose text changes every call (numbers) prints once per distinct shape, and a long text is capped."""
    counter = {"n": 0}

    def report(_live, _revs):
        counter["n"] += 1
        raise RuntimeError(f"leg {counter['n']} at {counter['n'] * 0.5} deg " + "x" * 400)

    monkeypatch.setattr(modegate, "report", report)
    live = _live(_session("on"))
    for _ in range(20):
        live.ready.push(live, [].append)
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1, err
    assert len(err[0]) <= readypush.MSG_MAX


def test_a_persistent_failure_tells_the_pages_once_after_a_streak(monkeypatch):
    """After READY_FAILS consecutive failures the pages get one error message (the Balance lock may be stale); not one per frame."""
    def boom(_live, _revs):
        raise RuntimeError("the document broke")

    monkeypatch.setattr(modegate, "report", boom)
    out: list[dict] = []
    live = _live(_session("on"))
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

    def boom(_live, _revs):
        raise RuntimeError("the document broke")

    monkeypatch.setattr(modegate, "report", boom)
    live = _live(_session("on"))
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
    live = _live(_session("on"))
    if where == "report":
        def boom(_live, _revs):
            raise _Hostile()

        monkeypatch.setattr(modegate, "report", boom)
        live.ready.push(live, [].append)
    else:
        def emit(_m: dict) -> None:
            raise _Hostile()

        live.ready.push(live, emit)


def test_a_hostile_exception_in_the_frame_loop_does_not_kill_the_session(monkeypatch):
    monkeypatch.setattr(realframe, "frame", lambda _live: {"type": "frame"})

    def boom(_live, _revs):
        raise _Hostile()

    monkeypatch.setattr(modegate, "report", boom)
    out: list[dict] = []
    live: Any = object.__new__(reallive.RealLive)
    live._stop, live._out, live.late_frames, live.ready = threading.Event(), out.append, 0, readypush.ReadyPush()
    live.gate = SimpleNamespace(watched=True)
    live.session = _session("on")
    live.spec, live.rig_kind, live.stage_max = SimpleNamespace(kind="real"), "platform", "S1"
    live._die = lambda why: out.append({"type": "fatal", "why": why})
    thread = threading.Thread(target=live._frames, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while sum(m["type"] == "frame" for m in out) < 10 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert thread.is_alive()
    finally:
        live._stop.set()
        thread.join(5)
    assert not any(m["type"] == "fatal" for m in out)


def test_the_streak_notice_is_retried_until_the_emit_takes_it(monkeypatch):
    """NIT: the notice is marked told only once the emit took it: an emit that fails at the streak's mark is tried again."""
    def boom(_live, _revs):
        raise RuntimeError("the document broke")

    monkeypatch.setattr(modegate, "report", boom)
    state = {"emit_ok": False}
    out: list[dict] = []

    def emit(m: dict) -> None:
        if m["type"] == "error" and not state["emit_ok"]:
            raise RuntimeError("emit broke")
        out.append(m)

    live = _live(_session("on"))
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
    def boom(_live, _revs):
        raise RuntimeError("x" * 500)

    monkeypatch.setattr(modegate, "report", boom)
    out: list[dict] = []
    live = _live(_session("on"))
    for _ in range(readypush.READY_FAILS):
        live.ready.push(live, out.append)
    text = [m for m in out if m["type"] == "error"][0]["message"]
    assert len(text) <= readypush.MSG_MAX and text.endswith("Balance may show its last state)")


@pytest.mark.parametrize("exc", [RuntimeError("x"), RecursionError("x"), OSError(28, "full")])
def test_say_drops_any_stderr_failure(exc, monkeypatch):
    monkeypatch.setattr(sys, "stderr", _Stderr(exc))
    readypush._say("readiness: x")  # BLOCK 1 direct: must not raise


def test_a_hostile_exception_is_named_by_type(monkeypatch, capsys):
    live = _live(_session("on"))
    monkeypatch.setattr(modegate, "report", lambda _l, _r: (_ for _ in ()).throw(_Hostile()))
    live.ready.push(live, [].append)  # BLOCK 2 effect: printed, not dropped
    assert "readiness: _Hostile: (no text)" in capsys.readouterr().err
