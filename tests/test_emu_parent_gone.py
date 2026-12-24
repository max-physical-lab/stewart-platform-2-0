"""An emulator launched by host/emu/process.py ends when its parent goes: the parent holds the write end of the child's stdin, so the
child's stdin reaching EOF means the parent is gone (host/emu/emulator.py main). Without it an orphaned emulator ran for 2 h on 12-01.
The other way round, the parent of a dead emulator keeps its device's name from the next one."""

from __future__ import annotations

import os
import subprocess

import pytest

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


def test_a_dead_emulators_device_name_is_not_the_next_ones() -> None:
    """Its hub goes on opening that name: another emulator behind it would be driven by a host that is not its own. What the hub finds is no
    device (Linux), or a line with nobody at the other end (macOS keeps the name while it is held)."""
    dead = launch(ball="golf")
    try:
        dead.proc.kill()
        dead.proc.wait()
        # the next emulator's, as open_pty() opens it, but at once: a second launch takes 2 s, and any program's pty may take a freed name meanwhile
        master, slave = os.openpty()
        try:
            assert os.ttyname(slave) != dead.device
            try:
                fd = os.open(dead.device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
            except FileNotFoundError:
                return
            try:
                # (what the dead one had sent, then end of file; a living one's line raises BlockingIOError)
                while os.read(fd, 4096):
                    pass
                with pytest.raises(OSError):
                    os.write(fd, b"\0")
            finally:
                os.close(fd)
        finally:
            os.close(master)
            os.close(slave)
    finally:
        dead.close()
