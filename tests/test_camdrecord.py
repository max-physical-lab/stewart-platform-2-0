"""The diagnostics' video commands follow camd's status and ownership."""

import pytest

from ident import camdrecord


class Camd:
    def __init__(self):
        self.state = {"profile": "board", "subscribers": 0, "recording": None, "video": None}
        self.actions = []
        self.refuse = False

    def status(self):
        return dict(self.state)

    def command(self, msg):
        self.actions.append(msg["action"])
        if msg["action"] == "record" and self.refuse:
            self.state["video"] = {"name": "someone-else"}
            raise RuntimeError("refused")
        if msg["action"] == "record":
            self.state["video"] = {"name": msg["name"]}
        elif msg["action"] == "stop":
            self.state["video"] = None
        else:
            self.state["profile"] = msg["name"]


def test_video_profile_record_stop_and_restore(monkeypatch):
    cam = Camd()
    monkeypatch.setattr(camdrecord, "status", cam.status)
    with camdrecord.video(cam, "mine", 20, profile="ball"):
        assert cam.state["video"]["name"] == "mine"
        assert cam.state["profile"] == "ball"
    assert cam.actions == ["profile", "record", "stop", "profile"]
    assert cam.state["video"] is None and cam.state["profile"] == "board"


def test_refused_record_does_not_stop_someone_else(monkeypatch):
    cam = Camd()
    cam.refuse = True
    monkeypatch.setattr(camdrecord, "status", cam.status)
    with pytest.raises(RuntimeError, match="refused"), camdrecord.video(cam, "mine", 20):
        pytest.fail("must not record")
    assert cam.actions == ["record"]
    assert cam.state["video"]["name"] == "someone-else"


def test_profile_cannot_switch_with_subscriber(monkeypatch):
    cam = Camd()
    cam.state["subscribers"] = 1
    monkeypatch.setattr(camdrecord, "status", cam.status)
    with pytest.raises(RuntimeError, match="subscriber"), camdrecord.video(cam, "mine", 20, "ball"):
        pytest.fail("must not record")
    assert not cam.actions


def test_record_timeout_does_not_stop_another_video(monkeypatch):
    cam = Camd()
    monkeypatch.setattr(camdrecord, "status", cam.status)
    ticks = iter([0.0, 11.0])
    monkeypatch.setattr(camdrecord.time, "monotonic", lambda: next(ticks))

    def no_record(msg):
        cam.actions.append(msg["action"])
        cam.state["video"] = {"name": "someone-else"}

    monkeypatch.setattr(cam, "command", no_record)
    with pytest.raises(TimeoutError, match="record did not take effect"), camdrecord.video(cam, "mine", 20):
        pytest.fail("must not record")
    assert cam.actions == ["record"]
    assert cam.state["video"]["name"] == "someone-else"


def test_cleanup_failure_keeps_original_error_in_exception_chain(monkeypatch):
    cam = Camd()
    monkeypatch.setattr(camdrecord, "status", cam.status)
    original_command = cam.command

    def command(msg):
        if msg["action"] == "stop":
            raise RuntimeError("stop failed")
        original_command(msg)

    monkeypatch.setattr(cam, "command", command)
    with pytest.raises(RuntimeError, match="stop failed") as raised:
        with camdrecord.video(cam, "mine", 20):
            raise ValueError("measurement failed")
    assert isinstance(raised.value.__context__, ValueError)
    assert str(raised.value.__context__) == "measurement failed"
