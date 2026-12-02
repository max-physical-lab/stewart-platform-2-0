"""Round 10 survivor M3: a drive's thaw is conditional on the Stop count it checked. A Stop admitted after that snapshot must keep the freeze
even when the Stop's token is already given back (the Stop has been applied): `thaw_if_no_stop` compares the epoch, not only the tokens."""

from __future__ import annotations

from types import SimpleNamespace

from tests.livestub import stops_for


def _live():
    live = SimpleNamespace(vision=SimpleNamespace(set_follow=lambda on, *a: None),
                           session=SimpleNamespace(host=SimpleNamespace(trim_frozen=False)))
    live.stops = stops_for(live)
    return live


def test_a_stop_admitted_after_the_drive_snapshot_keeps_the_freeze_even_when_its_token_is_back():
    live = _live()
    seen = live.stops.epoch  # the drive's snapshot of the Stop count (taken before its install)
    live.stops.admit("k", "stop", True, {"type": "power", "action": "stop"}, frozenset())  # a Stop: freeze, epoch 1, token 1
    live.stops.give_token()  # the Stop is applied: its token is back (tokens == 0)
    assert live.stops.tokens == 0 and live.session.host.trim_frozen is True
    live.stops.thaw_if_no_stop(seen)
    assert live.session.host.trim_frozen is True, "a drive thawed the trim over a Stop admitted after its snapshot"


def test_with_no_stop_since_the_snapshot_the_drive_thaws_the_trim():
    live = _live()
    live.session.host.trim_frozen = True
    seen = live.stops.epoch
    live.stops.thaw_if_no_stop(seen)
    assert live.session.host.trim_frozen is False


def test_a_pending_stop_token_also_keeps_the_freeze():
    live = _live()
    seen = live.stops.epoch
    live.stops.admit("k", "stop", True, {"type": "power", "action": "stop"}, frozenset())
    live.session.host.trim_frozen = True
    live.stops.thaw_if_no_stop(seen)
    assert live.session.host.trim_frozen is True
