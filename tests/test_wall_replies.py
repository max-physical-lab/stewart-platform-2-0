"""The wall's replies are decoded once (host/safety/guard.py wire_of, Safety.drain): the simulated session (host/commands.py walked) and the real
one (host/served/realwall.py) emit what drain gives, in the same words, and neither decodes the tuples itself (refactor C, finding #8)."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import cast

from host.safety.guard import Safety, wire_of

ROOT = Path(__file__).resolve().parent.parent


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


def test_no_second_decoder_of_the_wall_tuples():
    for rel in ("host/commands.py", "host/served/realwall.py"):
        src = (ROOT / rel).read_text()
        assert "the wall (" not in src, f"{rel} words the wall's error itself: use host/safety/guard.py wire_of"
        assert not re.search(r"msg\[0\]\s*==\s*\"(ranges|error)\"", src), f"{rel} decodes the wall's tuples: use Safety.drain"
        assert ".drain()" in src
