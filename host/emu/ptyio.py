"""The emulator's pty: the file-descriptor transport the board link is served on (the board side only)."""

from __future__ import annotations

import os
import select
from host.base.fdwrite import WRITE_TIMEOUT, write_within
from host.base.linkvocab import LinkClosed


class FdTransport:
    """A raw file descriptor (a pty's master or slave, a socket's fd): select for the read, a full write.
    `drop_when_full` (a non-blocking fd): a write that does not all go is LinkClosed at once instead of waiting
    (the emulator's uplink: a G474 does not wait for a PC that does not read)."""

    def __init__(self, fd: int, own: bool = True, drop_when_full: bool = False, write_timeout: float = WRITE_TIMEOUT):
        self.fd = fd
        self.own = own
        self.drop = drop_when_full
        self.write_timeout = write_timeout

    def read(self, timeout: float) -> bytes:
        try:
            ready, _, _ = select.select([self.fd], [], [], max(timeout, 0.0))
            if not ready:
                return b""
            data = os.read(self.fd, 4096)
        except BlockingIOError:
            return b""  # (readable by select, and nothing there by the time of the read: a pty does this; not a closed pipe)
        except (OSError, ValueError) as e:
            raise LinkClosed(f"fd {self.fd}: {e}") from e
        if not data:
            raise LinkClosed(f"fd {self.fd}: end of file")
        return data

    def write_some(self, data) -> int:
        """As much of `data` as the fd takes now (a non-blocking fd: 0 when full); LinkClosed on an error. The caller keeps the rest."""
        try:
            return os.write(self.fd, data)
        except BlockingIOError:
            return 0
        except (OSError, ValueError) as e:
            raise LinkClosed(f"fd {self.fd}: {e}") from e

    def write(self, data: bytes) -> None:
        """All of `data`, within `write_timeout`: a write that would block (EAGAIN, a full pipe) is waited for until then and is
        LinkClosed ("stuck") after it; with `drop_when_full` a write that does not all go is LinkClosed at once."""
        view = memoryview(data)
        try:
            if self.drop:
                try:
                    done = os.write(self.fd, view)
                except BlockingIOError:
                    done = 0
                if done != len(view):
                    raise LinkClosed(f"fd {self.fd}: full")
                return
            write_within(self.fd, data, self.write_timeout, f"fd {self.fd}")
        except LinkClosed:
            raise
        except (OSError, ValueError) as e:
            raise LinkClosed(f"fd {self.fd}: {e}") from e

    def close(self) -> None:
        if self.own:
            try:
                os.close(self.fd)
            except OSError:
                pass
