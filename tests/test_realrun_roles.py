"""RealRunner.roles: the two protocol checks (SwitchSource, StepSource) are decided once per host and equal isinstance."""

from types import SimpleNamespace
from typing import Any

from host.served.realrun import RealRunner, StepSource, SwitchSource


class _Step:
    trim = None
    path = "source"
    power = "on"


class _Both(_Step):
    switch = object()


class _Neither:
    pass


def _runner(host) -> Any:
    return SimpleNamespace(host=host, roles_of=None, _is_switch=False, _is_step=False)


def test_roles_equal_isinstance_and_are_cached_per_host():
    for host in (_Step(), _Both(), _Neither()):
        r = _runner(host)
        got = RealRunner.roles(r)
        assert got == (isinstance(host, SwitchSource), isinstance(host, StepSource))
        assert RealRunner.roles(r) == got
        assert r.roles_of is host


def test_roles_follow_a_host_swap():
    r = _runner(_Neither())
    assert RealRunner.roles(r) == (False, False)
    r.host = _Both()
    assert RealRunner.roles(r) == (True, True)
