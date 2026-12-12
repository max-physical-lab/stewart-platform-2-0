"""host/served/recvideo.py: a filmed run starts camd's video and ends the one it started."""

from host.calrun import boardrec
from host.served import recvideo


def _run(monkeypatch, refuse: bool) -> list[str]:
    said: list[str] = []

    def post(path: str, timeout: float = 5.0) -> dict:
        said.append(path)
        if refuse:
            raise OSError("camd is not answering")
        return {"ok": True}

    monkeypatch.setattr(boardrec, "camd_post", post)
    v = recvideo.Video("s2.A", 40.0)
    v.stop()
    v.thread.join(2.0)
    assert not v.thread.is_alive()
    return said


def test_the_video_is_named_for_the_record_and_stopped_with_it(monkeypatch):
    assert _run(monkeypatch, refuse=False) == ["/record?name=s2-a&mode=video&seconds=40", "/stop?mode=video"]


def test_a_refused_video_stops_nothing_of_another_s(monkeypatch):
    assert _run(monkeypatch, refuse=True) == ["/record?name=s2-a&mode=video&seconds=40"]
