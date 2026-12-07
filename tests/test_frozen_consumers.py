"""The legs daemon's consumers never reach its port (tests/test_legs_retired.py). boardrun has only `plan`: its drive is calrun.board.record."""

import sys

import pytest

from host.calrun import boardrun
from tests.test_legs_retired import LEGSD_PORT


def test_boardrun_has_no_drive_verb(monkeypatch):
    """`go` was a disabled stub that drove the retired legs daemon; argparse refuses it (the drive is the hub's calrun.board.record)."""
    monkeypatch.setattr(sys, "argv", ["x", "go"])
    with pytest.raises(SystemExit) as e:
        boardrun.main()
    assert e.value.code == 2 and not hasattr(boardrun, "DISABLED")


def test_no_consumer_reaches_the_legs_daemon():
    import vision.camd as camd

    retired = LEGSD_PORT  # the legs daemon's port (its one statement: tests/test_legs_retired.py)
    for m in (boardrun, camd):
        src = open(m.__file__ or "").read()
        assert f":{retired}" not in src and "ctl/status.txt" not in src and "legs_status" not in src, m.__name__
