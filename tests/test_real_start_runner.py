"""A REAL session starts on the rtcore daemon or does not start (#1346 A2).
`build` refuses a REAL spec on every other runner before it opens anything; the
refusal names the fix (CLAUDE.md rule 13). An emu spec is not checked. The runner
routes are tabled in tests/test_real_path_characterization.py, not here."""

from typing import Any, cast

import pytest

from host.rtclient import env as rtenv
from host.served import realbuild
from host.session import machsel

REAL = machsel.MachineSpec("real", None, "D6B0C1")


class _Reached(Exception):
    pass


def _reached(*_args, **_kwargs):
    raise _Reached


def _opened(*_args, **_kwargs):
    raise AssertionError("build opened something before the runner check")


def _names_the_fix(msg: str) -> None:
    assert "deploy/build-rtcore.sh" in msg
    assert "SP2_DAEMON_BIN=" in msg


@pytest.fixture
def daemon(tmp_path, monkeypatch):
    """A daemon file at the path the runner looks for."""
    path = tmp_path / "sp2-daemon-abc"
    path.write_bytes(b"")
    monkeypatch.setenv("SP2_DAEMON_BIN", str(path))
    return path


def test_a_real_start_without_the_daemon_is_refused_before_anything_opens(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_DAEMON_BIN", str(tmp_path / "sp2-daemon-abc"))
    monkeypatch.setattr(realbuild, "settle", _opened)
    monkeypatch.setattr(realbuild, "Twin", _opened)
    with pytest.raises(machsel.MachineRefused) as refused:
        realbuild.build(REAL, cast(Any, None), None, None)
    msg = str(refused.value)
    # the runner env.py resolved, and the daemon it looked for: the refusal must name both
    runner, _ = rtenv.runner("real")
    assert runner in msg
    assert str(rtenv.binary().path) in msg
    _names_the_fix(msg)


def test_a_real_start_on_the_daemon_goes_on_to_its_first_step(daemon, monkeypatch):
    monkeypatch.setattr(realbuild, "settle", _reached)
    with pytest.raises(_Reached):
        realbuild.build(REAL, cast(Any, None), None, None)


def test_real_refusal_is_none_on_the_daemon_else_names_runner_daemon_and_fix(daemon, monkeypatch, tmp_path):
    assert rtenv.real_refusal() is None  # the daemon is there
    monkeypatch.setenv("SP2_DAEMON_BIN", str(tmp_path / "sp2-daemon-none"))
    why = rtenv.real_refusal()
    assert why is not None
    # the runner env.py resolved and the daemon it looked for: the refusal must name both
    runner, _ = rtenv.runner("real")
    assert runner in why
    assert str(rtenv.binary().path) in why
    _names_the_fix(why)


def test_an_emu_start_is_not_checked_whatever_the_runner(tmp_path, monkeypatch):
    """The check is the REAL start's: an emu build goes on to its first step whatever the runner."""
    monkeypatch.setenv("SP2_DAEMON_BIN", str(tmp_path / "sp2-daemon-none"))
    monkeypatch.setattr(realbuild, "settle", _reached)
    with pytest.raises(_Reached):
        realbuild.build(machsel.parse("emu"), cast(Any, None), None, None)
