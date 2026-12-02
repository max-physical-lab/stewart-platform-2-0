"""The served session's admission surface, stood in for a test that calls a verb with a fake live (host/served/reallive.py RealLive):
`admitted_epoch` (the Stop count the command was admitted under: 0, no Stop in the test) and `check_stop` (a Stop since that count:
none here). A test passes its own fields beside them; a test that needs a Stop builds its own check_stop."""

from types import SimpleNamespace
from typing import Any


def live_stub(**fields: Any) -> SimpleNamespace:
    return SimpleNamespace(admitted_epoch=lambda: 0, check_stop=lambda epoch: None, **fields)
