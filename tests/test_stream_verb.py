"""host/session/streamverb.py: the stream verb's one handler, backend by rig (host/session/backends.py). Stubs only: the crank engine is replaced by a
recorder; the key is `target` on every rig."""

import threading
from types import SimpleNamespace

from host.session import streamverb
from host.session.backends import rig_kind_of
from tests.livestub import live_stub, runner_stub, session_stub


def platform_live():
    return SimpleNamespace(rig_kind="platform", crank=None)


def crank_live():
    return live_stub(
        rig_kind="crank-level",
        crank=SimpleNamespace(lock=threading.Lock(), note=None),
        stops=SimpleNamespace(check=lambda epoch: None),
        session=session_stub(),  # (a served crank rig has a session: the driving gate reads its machine)
        admitted_epoch=lambda: 0,
    )


def test_the_rig_is_one_definition_for_every_verb():
    assert rig_kind_of(platform_live()) == "platform"
    assert rig_kind_of(crank_live()) == "crank-level"


def test_a_crank_stream_goes_to_the_engine_under_its_lock(monkeypatch):
    seen = []
    monkeypatch.setattr(
        streamverb.rigverbs, "stream", lambda eng, msg, epoch=None: seen.append(msg["target"]) or "streamed"
    )
    live = crank_live()
    streamverb.stream(live, 1, {"type": "stream", "target": 40.0})
    assert seen == [40.0] and live.crank.note == "streamed"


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
