"""Who holds a single-owner device: `<state>/run/<name>.owner`, a JSON note {pid, label, device, since, started, token, git}. The mechanism is
hw-console's (`hwc.ops.owner`: Note, Owned, Unreadable, alive, lsof); this module binds it to this repo's run directory and checkout.

Two devices have one: the G474's serial port (`SERIAL`; the lock itself is the port's, the daemon's exclusive open (`rtcore/crates/sp2-daemon/src/serial_port.rs`,
flock + TIOCEXCL), the note only names the holder so the loser says who won) and the board camera (vision/camowner.py,
written by camd). A second opener refuses before it opens the device. A note whose process is dead (or unreadable) is no owner: a
crash leaves nothing held. A pid reused by another process is dead too: the note records the holder's start time (`started`), and a
process that does not start when the note says is not its holder (`alive`). `token` names one claim: a release removes the note only when
the token matches, so an older claim from this same process cannot remove a newer one's note. A process removes only its own note.
stdlib plus psutil (already a project dependency; the bench and lab tools import this module)."""

from hwc.ops import owner as _owner
from hwc.ops.owner import LSOF_TTL, START_TOLERANCE, Owned, Unreadable, alive, lsof

from . import paths


class Note(_owner.Note):
    """hwc's Note bound to this repo: its note lives in `<state>/run/` (paths.run_dir, read at each use) and records this checkout's HEAD."""

    def __init__(self, name: str, thing: str):
        super().__init__(
            name, thing, run_dir=paths.run_dir, repo_root=paths.ROOT
        )  # thing: how a refusal names the device ("the serial port")


SERIAL = Note("serial", "the serial port is")
path, read, describe, draft, claim, release, refuse_if_owned, holder = (
    SERIAL.path,
    SERIAL.read,
    SERIAL.describe,
    SERIAL.draft,
    SERIAL.claim,
    SERIAL.release,
    SERIAL.refuse_if_owned,
    SERIAL.holder,
)
__all__ = [
    "LSOF_TTL",
    "SERIAL",
    "START_TOLERANCE",
    "Note",
    "Owned",
    "Unreadable",
    "alive",
    "claim",
    "describe",
    "draft",
    "holder",
    "lsof",
    "path",
    "read",
    "refuse_if_owned",
    "release",
]


def open_serial(device: str, baud: int = 115200, *, timeout: float = 0, write_timeout: float | None = None):
    """The one pyserial opener of a serial port this project drives (bench tools: the LED board, host/link retired #1303): exclusive, so a second
    process (or a terminal program) on the same port cannot stream against ours. Raises pyserial's errors as they are."""
    import serial  # pyserial: only a port's user needs it

    return serial.Serial(device, baud, timeout=timeout, write_timeout=write_timeout, exclusive=True)
