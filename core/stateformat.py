"""The state folder's format: one number for all the files a hub keeps there (core/paths.py state_dir), so that a version older than the files
is refused before it reads them wrong. A hub puts its FORMAT in the folder before it writes anything (`mark`, host/server.py), and the deploy
asks the version it is about to start (`host.server --check`, host/tools/preflight.py), so going back past a change of format is refused by
the older version itself, while the newer one still serves.

Raise FORMAT in the commit that changes what is kept so that the version before it would misread it: another layout, a field that changes what
the others mean. A field an older version may ignore, and may drop when it writes the file, does not need it. Files that also travel alone
(the calibration, a tape, a routine) name their own format besides."""

from core import paths
from hwc.ops import durable

FORMAT = 1
NAME = "state_format"


def found() -> int:
    """The format the folder is in; 0: from before there was a number."""
    try:
        return int((paths.state_dir() / NAME).read_text())
    except FileNotFoundError:
        return 0


def mark() -> None:
    """The folder is in this version's format from now on. A newer number stays: a switch that failed goes back to the older version without
    asking it, and the files the newer one wrote are still there."""
    if found() < FORMAT:
        path = paths.state_dir() / NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        durable.replace_file(path, f"{FORMAT}\n".encode())
