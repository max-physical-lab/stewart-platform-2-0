"""host/served/recvideo.py: a filmed run starts camd's video and ends the one it started."""

import threading

from host.calrun import camdctl
from host.served import recvideo


def _run(monkeypatch, refuse: bool) -> list[str]:
    said: list[str] = []

    def post(path: str, timeout: float = 5.0) -> dict:
        said.append(path)
        if refuse:
            raise OSError("camd is not answering")
        return {"ok": True}

    monkeypatch.setattr(camdctl, "camd_post", post)
    v = recvideo.Video("s2.A", 40.0)
    v.stop()
    v.thread.join(2.0)
    assert not v.thread.is_alive()
    return said


def test_the_video_is_named_for_the_record_and_stopped_with_it(monkeypatch):
    assert _run(monkeypatch, refuse=False) == ["/record?name=s2-a&mode=video&seconds=40", "/stop?mode=video"]


def test_a_refused_video_stops_nothing_of_another_s(monkeypatch):
    assert _run(monkeypatch, refuse=True) == ["/record?name=s2-a&mode=video&seconds=40"]


def test_the_next_runs_video_waits_for_the_stop_of_the_last_one(monkeypatch):
    """One run takes another's place under one lock (host/served/realhold.py `make_way`), and camd films one run at a time: a record it hears before
    the stop is refused, and the second run has no video."""
    said: list[str] = []
    asked, answer = threading.Event(), threading.Event()

    def post(path: str, timeout: float = 5.0) -> dict:
        if path.startswith("/stop"):
            asked.set()
            assert answer.wait(5.0)
        said.append(path.split("&")[0])
        return {"ok": True}

    monkeypatch.setattr(camdctl, "camd_post", post)
    first = recvideo.Video("one", 40.0)
    first.stop()
    second = recvideo.Video("two", 40.0)
    assert asked.wait(5.0)
    second.thread.join(0.2)  # (time enough for a record that does not wait)
    answer.set()
    second.stop()
    second.thread.join(5.0)
    assert said == ["/record?name=one", "/stop?mode=video", "/record?name=two", "/stop?mode=video"]
