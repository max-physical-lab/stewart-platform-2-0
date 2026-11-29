"""host/streamverb.py: the stream verb's one handler, backend by machine and rig (host/backends.py). Stubs only: the crank engine and the sim's
certified stream are replaced by recorders; the key is `target` on every rig."""

import threading
from types import SimpleNamespace

import pytest

from host import streamverb
from host.backends import SIM, where


def sim_live(mode="stream", entering=None):
    return SimpleNamespace(mode=mode, entering=entering, held=None, target_by=None, motion=SimpleNamespace(plan=None))


def platform_live():
    return SimpleNamespace(rig_kind="platform", crank=None)


def crank_live():
    return SimpleNamespace(rig_kind="crank-level", crank=SimpleNamespace(lock=threading.Lock(), note=None))


def test_where_is_one_definition_for_every_verb():
    assert where(sim_live()) == (SIM, "platform")
    assert where(platform_live()) == ("real", "platform")
    assert where(crank_live()) == ("real", "crank-level")


def test_the_platform_stream_is_refused_on_the_real_machine_until_its_table_is_loaded():
    with pytest.raises(ValueError, match="not on the real machine yet"):
        streamverb.stream(platform_live(), 1, {"type": "stream", "target": [0] * 6})


def test_a_crank_stream_goes_to_the_engine_under_its_lock(monkeypatch):
    seen = []
    monkeypatch.setattr(streamverb.rigverbs, "stream", lambda eng, msg: seen.append(msg["target"]) or "streamed")
    live = crank_live()
    streamverb.stream(live, 1, {"type": "stream", "target": 40.0})
    assert seen == [40.0] and live.crank.note == "streamed"


def test_a_sim_stream_needs_the_stream_mode_first():
    with pytest.raises(ValueError, match="switch to Stream first"):
        streamverb.stream(sim_live(mode="idle"), 1, {"type": "stream", "target": [0] * 6})


def test_a_sim_stream_on_its_way_in_keeps_the_latest_target_under_target(monkeypatch):
    live = sim_live(entering=(0.0,))
    streamverb.stream(live, 7, {"type": "stream", "target": [1.0, 0, 0, 0, 0, 0]})
    assert live.target_by == 7 and live.held is not None
