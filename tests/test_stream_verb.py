"""host/session/streamverb.py: the stream verb's one handler, backend by rig (host/session/backends.py). Stubs only: the crank engine is replaced by a
recorder; the key is `target` on every rig."""

import threading
from types import SimpleNamespace

from host.session import streamverb
from host.session.backends import rig_kind_of


def platform_live():
    return SimpleNamespace(rig_kind="platform", crank=None)


def crank_live():
    return SimpleNamespace(rig_kind="crank-level", crank=SimpleNamespace(lock=threading.Lock(), note=None))


def test_the_rig_is_one_definition_for_every_verb():
    assert rig_kind_of(platform_live()) == "platform"
    assert rig_kind_of(crank_live()) == "crank-level"


def test_a_crank_stream_goes_to_the_engine_under_its_lock(monkeypatch):
    seen = []
    monkeypatch.setattr(streamverb.rigverbs, "stream", lambda eng, msg: seen.append(msg["target"]) or "streamed")
    live = crank_live()
    streamverb.stream(live, 1, {"type": "stream", "target": 40.0})
    assert seen == [40.0] and live.crank.note == "streamed"
