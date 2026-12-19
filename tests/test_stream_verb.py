"""The platform stream retargets under the runner lock."""

from tests.livestub import live_stub, runner_stub, session_stub


def test_a_retarget_of_a_running_stream_walks_under_the_runner_lock(monkeypatch):
    """The re-target reaches the wall while the runner's lock is held (lock order runner -> wall, realwall._follow): a Stop that checks
    under that lock sees a retarget either wholly before it or refused, never one walked after it."""
    from types import SimpleNamespace
    import threading

    from host.session import streamverb

    class _Stream:
        pass

    monkeypatch.setattr(streamverb, "Stream", _Stream)
    mode = _Stream()
    seen: list[bool] = []
    lock = threading.Lock()
    wall = SimpleNamespace(mode=mode, stream=lambda target: seen.append(lock.locked()))
    s = session_stub(runner=runner_stub(lock=lock), host=SimpleNamespace(mode=mode), require_on=lambda *a, **k: None)
    live = live_stub(
        wall=wall, session=s, crank=None, stops=SimpleNamespace(check=lambda epoch: None), admitted_epoch=lambda: 0
    )
    monkeypatch.setattr(streamverb, "as_pose", lambda t: t)
    streamverb.stream(live, "page", {"target": [0.0]})
    assert seen == [True], "the retarget walked without the runner's lock"
