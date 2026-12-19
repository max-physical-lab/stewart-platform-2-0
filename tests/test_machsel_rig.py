"""Only platform configurations may open a hub."""

from types import SimpleNamespace
from typing import cast

import pytest

from host import server
from host.link.calmodel import IDENTITY
from host.served.rtrun import RtRunner
from host.session.host import Host
from tests.manualclock import ManualClock
from tests.rtstub import rt_machine
from host.session import machsel


def test_crank_rig_is_refused_by_name_at_start(monkeypatch):
    monkeypatch.setenv("SP2_RIG", "crank-level")
    with pytest.raises(ValueError, match="SP2_RIG 'crank-level'.*#1570.*#1490.*platform"):
        server.make_app()


def test_platform_is_the_default_and_only_named_rig(monkeypatch):
    monkeypatch.delenv("SP2_RIG", raising=False)
    assert machsel.rig_kind() == "platform"
    monkeypatch.setenv("SP2_RIG", "platform")
    assert machsel.rig_kind() == "platform"


def test_runner_rejects_a_non_host_before_stopping_the_current_runner(monkeypatch):
    clock = ManualClock()
    current = object()
    runner = RtRunner(current, rt_machine(IDENTITY), clock)
    monkeypatch.setattr(runner, "thread", SimpleNamespace(is_alive=lambda: True))
    monkeypatch.setattr(runner, "stop", lambda: pytest.fail("the current runner was stopped"))
    with pytest.raises(NotImplementedError, match="requires a platform Host"):
        runner.attach(cast(Host, object()))
    assert runner.host is current
