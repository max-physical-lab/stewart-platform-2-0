"""host/served/reallive.py's companions (the hook the shadow and the skip monitor use): a session's companions are stopped before the drives are told stop, so
nothing of theirs is still writing when the link closes. Pure: a stub session (no link, no threads)."""

from types import SimpleNamespace
from typing import Any, cast

from host.served import reallive


class _Companion:
    def __init__(self, log: list, name: str):
        self.log, self.name = log, name

    def start(self) -> None:
        self.log.append(f"{self.name} start")

    def stop(self) -> None:
        self.log.append(f"{self.name} stop")


class _Session:
    def __init__(self, log: list):
        self.log = log

    def close(self, stop: bool) -> None:
        self.log.append(f"close stop={stop}")


def test_companions_stop_before_the_drives_are_told_to_stop():
    log: list = []
    live = reallive.RealLive(cast(Any, _Session(log)), cast(Any, SimpleNamespace(kind="real")), {}, lambda m: None, None, 1.0)
    live.companions.extend([_Companion(log, "a"), _Companion(log, "b")])
    live._shutdown()
    assert log == ["a stop", "b stop", "close stop=True"], log


def test_companions_stop_once_however_often_the_session_ends():
    log: list = []
    live = reallive.RealLive(cast(Any, _Session(log)), cast(Any, SimpleNamespace(kind="real")), {}, lambda m: None, None, 1.0)
    live.companions.append(_Companion(log, "a"))
    live._shutdown()
    live._shutdown()
    assert log == ["a stop", "close stop=True"], log
