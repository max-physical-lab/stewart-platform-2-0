"""A REAL relink on a runner other than rtcore is refused, and no machine is built (#1429).

The relink walks Session.opened into machsel._open_link. The daemon was there when the hub started and is gone when the relink tries, so
real_refusal is set: the try must refuse with that text and build neither the Python machine (RealMachine) nor the daemon's (RtMachine).
The daemon is a file moved away; the machines are recorders and the twin a stub; the calibration and the port claim are real (tests/relink_box.py)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NoReturn, cast

import pytest

from host.rules.opening import Opening
from host.rtclient import env as rtenv
from host.served import relink as relink_mod
from host.served.reallive import RealLive
from host.served.realsession import Session
from host.session import machsel

from tests.relink_box import isolate, port_is_unmarked


class _Reached(Exception):
    """Raised by a machine recorder: the try stops at the point where a machine would have been built."""


class _NoTwin:
    """The hub's twin as the relink's open uses it on this path: its prepare (`get`) and its close."""

    def get(self) -> None:
        return None

    def close(self) -> None:
        return None


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    isolate(tmp_path, monkeypatch)


def _recorder(name: str, built: list[str]) -> Callable[..., NoReturn]:
    def build(*_args: object, **_kwargs: object) -> NoReturn:
        built.append(name)
        raise _Reached

    return build


def test_a_relink_on_real_without_the_daemon_is_refused_and_builds_no_machine(tmp_path, monkeypatch):
    daemon = tmp_path / "sp2-daemon-abc"
    daemon.write_bytes(b"")
    monkeypatch.setenv("SP2_DAEMON_BIN", str(daemon))
    monkeypatch.delenv("SP2_RTCORE", raising=False)
    daemon.rename(tmp_path / "sp2-daemon-abc.moved")  # the hub started on the daemon; it is gone when the relink tries
    why = rtenv.real_refusal()
    assert why is not None

    built: list[str] = []
    monkeypatch.setattr(machsel, "RealMachine", _recorder("RealMachine", built))
    monkeypatch.setattr(machsel, "RtMachine", _recorder("RtMachine", built))

    absent = Session.absent("no USB device with serial 'D6B0C1' is plugged in")
    live = RealLive(
        cast(Any, absent),
        machsel.parse("real:sn:D6B0C1"),
        {},
        lambda m: None,
        None,
        1.0,
        opening=Opening(),
        twin=cast(Any, _NoTwin()),
    )
    relink = relink_mod.Relink(live, live.spec, first=0.0)
    reported: list[tuple[str, str]] = []
    machine = live.session.machine
    real_update = machine.update

    def update(text: str, cause: str = "no_board") -> None:
        reported.append((text, cause))
        relink.request_stop()  # one try only: the relink would otherwise go on
        real_update(text, cause)

    monkeypatch.setattr(machine, "update", update)
    relink.run()

    assert built == []  # no machine was built on any runner
    assert len(reported) == 1
    text, cause = reported[0]
    assert text.startswith(why)  # the refusal is real_refusal's text, with the relink's retry note after it
    assert cause == "refused"
    assert port_is_unmarked()
