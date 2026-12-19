"""#1513 review R1 (contract-review): the reference sp2-daemon holds is the last one sent, so a keeper's send computed under the old
calibration can land after set_calib's or adopt's own CONFIG. RtMachine's dedupe (what it last sent) must then not skip the new calibration's
send: set_calib and adopt forget what was sent, and the `calib` setter's send, serialized behind any send in flight, is the last word.

A deterministic schedule with events, no daemon: `_call_rpc` stands for the daemon and keeps the q_ref it was last given."""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from host.rtclient.machine import RtMachine
from tests.test_rtclient_adopt import BASE
from tests.test_rtclient_e2e import named

OLD = BASE
NEW = replace(BASE, turns=tuple(t + (1 if i == 5 else 0) for i, t in enumerate(BASE.turns)))  # leg 5: one turn more
REF = {OLD.turns: (0.1,) * 6, NEW.turns: (0.2,) * 6}  # the keeper's reference per frame


class StubDaemon(RtMachine):
    """An opened RtMachine whose daemon is a dict: the q_ref it holds. The keeper's send (thread K) is taken after the other thread's
    (O's) adopt/config, and O wakes only once K has finished: the interleaving that lost the new reference."""

    def __init__(self) -> None:
        super().__init__("stub", OLD, named(Path("/nonexistent/sp2-daemon")))
        self.boot_ref = lambda cal: REF[cal.turns]
        self.held: tuple | None = REF[OLD.turns]
        self.k_in, self.o_applied, self.k_done = threading.Event(), threading.Event(), threading.Event()
        self._client = cast(Any, object())  # opened (its spawn config carried the old reference)
        self.refresh_ref()  # (dedupe primed: what the daemon holds)

    def _snap(self) -> None:
        return None  # no reads: set_calib sends its CONFIG alone (no ORIGIN)

    def _call_rpc(self, cmd: str, params: dict[str, Any] | None = None) -> str:
        assert params is not None
        name = threading.current_thread().name
        if cmd == "q_ref" and name == "K":
            self.k_in.set()
            assert self.o_applied.wait(5)
            self.held = tuple(params["q_ref"])  # the daemon takes K's after O's CONFIG
        elif cmd in ("adopt", "config") and name == "O":
            self.held = tuple(params["cfg"]["q_ref"])
            self.o_applied.set()
            assert self.k_done.wait(5)  # O's thread wakes after K has finished its send
        elif cmd == "q_ref":
            self.held = tuple(params["q_ref"])
        return "ok"


@pytest.mark.parametrize("verb", ["adopt", "set_calib"])
def test_a_keeper_send_under_the_old_calibration_never_outlasts_the_new_one(verb):
    m = StubDaemon()
    moved = REF[OLD.turns]

    def keeper() -> None:
        REF[OLD.turns] = (0.15,) * 6  # the keeper wrote a new pose in the old frame: its send is due
        try:
            m.refresh_ref()
        finally:
            REF[OLD.turns] = moved
            m.k_done.set()

    def other() -> None:
        assert m.k_in.wait(5)
        if verb == "adopt":
            assert m.adopt(NEW)
        else:
            m.set_calib(NEW)

    k, o = threading.Thread(target=keeper, name="K"), threading.Thread(target=other, name="O")
    for t in (k, o):
        t.start()
    for t in (k, o):
        t.join(10)
    assert not k.is_alive() and not o.is_alive()
    assert m.calib == NEW
    assert m.held == REF[NEW.turns], (
        f"after {verb} the daemon holds {m.held}, the old frame's reference, not the new calibration's {REF[NEW.turns]}"
    )
