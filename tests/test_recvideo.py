"""host/served/recvideo.py: a filmed run starts camd's video and ends the one it started."""

import threading

from host.calrun import camdctl
from host.served import recvideo
from tests.waiting import wait_until


def _run(monkeypatch, refuse: bool) -> list[str]:
    said: list[str] = []

    def post(path: str, timeout: float = 5.0) -> dict:
        said.append(path)
        if refuse:
            raise OSError("camd is not answering")
        return {"ok": True}

    monkeypatch.setattr(camdctl, "camd_post", post)
    v = recvideo.Video("s2.A", 40.0)
    wait_until(lambda: said, 2.0, "the film's record")
    v.stop()
    v.thread.join(2.0)
    assert not v.thread.is_alive()
    return said


def test_the_video_is_named_for_the_record_and_stopped_with_it(monkeypatch):
    assert _run(monkeypatch, refuse=False) == ["/record?name=s2-a&mode=video&seconds=40", "/stop?mode=video"]


def test_a_run_that_takes_anothers_place_is_filmed_too(monkeypatch):
    """camd films one run at a time and refuses a second; the first film's stop and the next one's record are sent by two threads."""
    tried = threading.Event()
    filming: list[str] = []
    refused: list[str] = []

    def post(path: str, timeout: float = 5.0) -> dict:
        if path.startswith("/stop"):
            tried.wait(0.3)  # (the next film's record, when it does not wait for this answer, comes first)
            filming.clear()
        elif filming:
            refused.append(path)
            tried.set()
            return {"ok": False, "msg": "a video is being recorded"}
        else:
            filming.append(path)
        return {"ok": True}

    monkeypatch.setattr(camdctl, "camd_post", post)
    one = recvideo.Video("one", 40.0)
    wait_until(lambda: filming, 2.0, "the first film")
    one.stop()
    two = recvideo.Video("two", 40.0)
    one.thread.join(2.0)
    wait_until(lambda: filming or refused, 2.0, "the second film's answer")
    assert not refused and filming == ["/record?name=two&mode=video&seconds=40"]
    two.stop()
    two.thread.join(2.0)
    assert not two.thread.is_alive()


def test_a_run_that_is_over_before_its_film_began_has_none(monkeypatch):
    """Three runs in a row, the second taken off while the first film still ran."""
    said: list[str] = []

    def post(path: str, timeout: float = 5.0) -> dict:
        said.append(path.split("&")[0])
        return {"ok": True}

    monkeypatch.setattr(camdctl, "camd_post", post)
    one = recvideo.Video("one", 40.0)
    wait_until(lambda: said, 2.0, "the first film")
    two = recvideo.Video("two", 40.0)
    two.stop()
    three = recvideo.Video("three", 40.0)
    one.stop()
    wait_until(lambda: "/record?name=three" in said, 2.0, "the third film")
    three.stop()
    for v in (one, two, three):
        v.thread.join(2.0)
        assert not v.thread.is_alive()
    assert said == ["/record?name=one", "/stop?mode=video", "/record?name=three", "/stop?mode=video"]


def test_a_refused_video_stops_nothing_of_another_s(monkeypatch):
    assert _run(monkeypatch, refuse=True) == ["/record?name=s2-a&mode=video&seconds=40"]
