"""An emulator launched by host/emu/process.py ends when its parent goes: the parent holds the write end of the child's stdin, so the
child's stdin reaching EOF means the parent is gone (host/emu/emulator.py main). Without it an orphaned emulator ran for 2 h on 12-01."""

from __future__ import annotations

import subprocess

from host.emu.process import launch


def test_emulator_exits_when_its_parent_closes_stdin() -> None:
    ep = launch(ball="golf")
    try:
        assert ep.proc.poll() is None
        assert ep.proc.stdin is not None
        ep.proc.stdin.close()  # the parent is gone: the child reads EOF on its stdin
        try:
            rc = ep.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            raise AssertionError("the emulator kept running after its stdin reached EOF") from None
        assert rc is not None
    finally:
        ep.close()
