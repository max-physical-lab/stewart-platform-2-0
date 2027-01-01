"""host/served/reallive.py's companions (the hook the unplug watch and the skip monitor use): a session's companions are stopped before the drives are told stop, so
nothing of theirs is still writing when the link closes. Pure: a stub session (no link, no threads)."""

from types import SimpleNamespace
from typing import Any, cast

from host.served import reallive
from tests.livestub import LeaseStub, session_stub


class _Companion:
    def __init__(self, log: list, name: str):
        self.log, self.name = log, name

    def start(self) -> None:
        self.log.append(f"{self.name} start")

    def stop(self) -> None:
        self.log.append(f"{self.name} stop")


def _session(log: list) -> Any:
    """The served session's teardown surface (tests/livestub.py session_stub); its close is the one this test records."""
    return session_stub(close=lambda stop: log.append(f"close stop={stop}"))


def test_companions_stop_before_the_drives_are_told_to_stop():
    log: list = []
    live = reallive.RealLive(
        cast(Any, _session(log)), cast(Any, SimpleNamespace(kind="real")), {}, lambda m: None, LeaseStub(), 1.0
    )
    live.companions.extend([_Companion(log, "a"), _Companion(log, "b")])
    live.end.shutdown()
    assert log == ["a stop", "b stop", "close stop=True"], log


def test_companions_stop_once_however_often_the_session_ends():
    log: list = []
    live = reallive.RealLive(
        cast(Any, _session(log)), cast(Any, SimpleNamespace(kind="real")), {}, lambda m: None, LeaseStub(), 1.0
    )
    live.companions.append(_Companion(log, "a"))
    live.end.shutdown()
    live.end.shutdown()
    assert log == ["a stop", "close stop=True"], log
