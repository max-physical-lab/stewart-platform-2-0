"""The Stop lifecycle as the served machine admits it (host/served/stopadmission.py): a Stop bumps the Stop count and takes its token; a
command admitted before the Stop is voided; a Stop still pending refuses drives. The trim's freeze is the daemon's, mirrored into the host
(the runner's telemetry read-back, #1678): admission itself writes no freeze.
Each test is one scenario of the table in the round-15 review (no emulator: the admission is the same code the emulator runs)."""

from types import SimpleNamespace

import pytest

from host.served.stopadmission import PENDING_WHY
from tests.livestub import live_stub, session_stub, stops_for

DRIVE = frozenset({"move"})


def _live():
    """A served session whose host has a trim, and the admission over it (as the served machine has)."""
    host = SimpleNamespace(trim_frozen=False)
    live = live_stub(session=session_stub(host=host, machine=None), vision=None)
    live.stops = stops_for(live)
    return live


def _stop(live) -> None:
    """A Stop as the page sends it: admitted, then its run finished (the token given back)."""
    assert live.stops.admit("stop", "stop", True, {"type": "power", "action": "stop"}, frozenset()) is None
    live.stops.give_token()


def test_a_stop_freezes_the_trim_and_its_finished_run_leaves_it_frozen():
    live = _live()
    _stop(live)
    assert live.session.host.trim_frozen is False, "the admission wrote the freeze itself"
    live.session.host.trim_frozen = True  # the daemon's freeze, mirrored in from its telemetry
    assert live.stops.tokens == 0
    with pytest.raises(ValueError, match="froze the trim"):
        live.stops.trim_check(live.stops.epoch)


def test_a_drive_admitted_before_a_stop_is_voided_by_it():
    live = _live()
    assert live.stops.admit("drive", "move", False, {"type": "move"}, DRIVE) is None
    epoch = live.stops.admitted_epoch(0)  # the command's epoch (the drive's)
    _stop(live)
    with pytest.raises(ValueError, match="Stop came"):
        live.stops.check(epoch)


def test_a_drive_is_refused_while_a_stop_is_still_pending():
    live = _live()
    assert live.stops.admit("stop", "stop", True, {"type": "power", "action": "stop"}, frozenset()) is None
    assert live.stops.admit("drive", "move", False, {"type": "move"}, DRIVE) == PENDING_WHY


def test_a_trim_admitted_before_a_stop_is_refused_after_it():
    live = _live()
    epoch = live.stops.admitted_epoch(None)
    _stop(live)
    with pytest.raises(ValueError):
        live.stops.trim_check(epoch)
