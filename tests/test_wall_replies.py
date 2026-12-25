"""The wall's replies in wire form (host/safety/guard.py wire_of, Safety.drain): the served session (host/served/realwall.py) emits what drain
gives, in the wall's words."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

from host.safety.guard import Safety, wire_of


def test_error_words_are_the_wall_s():
    assert wire_of(("error", "stream", "boom", 3, 9)) == {"type": "error", "message": "the wall (stream): boom"}


def test_ranges_go_to_the_page_that_asked():
    rep = {"pose": [0.0] * 6, "lo": [-1.0] * 6, "hi": [1.0] * 6, "why": [None] * 6, "us": 3}
    assert wire_of(("ranges", "page-a", rep)) == {"type": "ranges", "to": "page-a", **rep}


def test_drain_empties_the_replies_in_wire_form():
    stub = SimpleNamespace(replies=[("error", "gate", "gone"), ("ranges", "p", {"pose": [0.0]})])
    out = Safety.drain(cast(Safety, stub))
    assert out == [{"type": "error", "message": "the wall (gate): gone"}, {"type": "ranges", "to": "p", "pose": [0.0]}]
    assert stub.replies == []
