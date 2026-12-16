"""The Stop lifecycle as the served machine admits it (host/served/stopadmission.py): a Stop freezes the trim and bumps the Stop count; a
command admitted before the Stop is voided; a Stop still pending refuses drives; a finished Stop thaws only for a drive admitted after it.
Each test is one scenario of the table in the round-15 review (no emulator: the admission and the freeze are the same code the emulator runs)."""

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
    assert live.session.host.trim_frozen is True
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


def test_a_drive_admitted_after_a_finished_stop_thaws_the_trim():
    live = _live()
    _stop(live)
    epoch = live.stops.epoch  # a new drive: admitted and installed after the Stop
    assert live.stops.admit("drive", "move", False, {"type": "move"}, DRIVE) is None
    live.stops.thaw_if_no_stop(epoch)
    assert live.session.host.trim_frozen is False


def test_a_drive_admitted_before_a_finished_stop_does_not_thaw_the_trim():
    """Round 10 survivor M3: the thaw compares the Stop count (epoch) the drive saw, not only the tokens: the Stop's token is already back."""
    live = _live()
    assert live.stops.admit("drive", "move", False, {"type": "move"}, DRIVE) is None
    epoch = live.stops.epoch  # the drive's install checks this count
    _stop(live)
    live.stops.thaw_if_no_stop(epoch)
    assert live.session.host.trim_frozen is True, "a drive admitted before the Stop thawed the freeze"


def test_a_stop_still_pending_does_not_thaw_the_trim():
    live = _live()
    _stop(live)
    assert (
        live.stops.admit("stop", "stop", True, {"type": "power", "action": "stop"}, frozenset()) is None
    )  # a second Stop, its token held
    live.stops.thaw_if_no_stop(live.stops.epoch)
    assert live.session.host.trim_frozen is True


def test_two_stops_thaw_only_when_both_have_finished():
    live = _live()
    for _ in range(2):
        assert live.stops.admit("stop", "stop", True, {"type": "power", "action": "stop"}, frozenset()) is None
    live.stops.give_token()
    live.stops.thaw_if_no_stop(live.stops.epoch)
    assert live.session.host.trim_frozen is True, "the first of two Stops thawed the freeze"
    live.stops.give_token()
    live.stops.thaw_if_no_stop(live.stops.epoch)
    assert live.session.host.trim_frozen is False


def test_a_trim_admitted_before_a_stop_is_refused_after_it():
    live = _live()
    epoch = live.stops.admitted_epoch(None)
    _stop(live)
    with pytest.raises(ValueError):
        live.stops.trim_check(epoch)
