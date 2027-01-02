"""#1677: the daemon's kv replies to `light`/`fan`/`mpwr` (`RtMachine._kv` callers) must carry every key they are read for.

A reply missing a key (daemon/hub skew) used to read as a measured default: lamp and fan level 0, the motor supply cached as
'off'. Now a missing or unparsable key refuses with ValueError (the path a malformed number already took), and a refused motor-power
reply leaves the cached supply as it was. No daemon: a stub subclass answers `_call_rpc` from a dict the test mutates between calls.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from hwc.motor import wire
from host.link.calmodel import IDENTITY
from hwc.motor.daemonbin import Binary
from host.rtclient.machine import RtMachine
from hwc.motor.linkvocab import FAN_QUERY, LIGHT_QUERY, MPWR_ON, MPWR_QUERY


class _KvMachine(RtMachine):
    """An RtMachine whose daemon RPC answers from `replies` (mutated by the test between calls, never opened)."""

    def __init__(self, replies: dict[str, str]) -> None:
        self._replies = replies
        super().__init__("stub", IDENTITY, Binary("env", Path("/nonexistent/sp2-daemon"), present=False))

    def _call_rpc(self, cmd: str, params: dict[str, Any] | None = None) -> str:
        return self._replies[cmd]


def test_complete_replies_read_as_they_did():
    m = _KvMachine(
        {
            "light": "level=250",
            "fan": "level=500 pm=145 duty=160 kick=true",
            "mpwr": "on=true ms=1200 dwell_ms=0",
        }
    )
    assert m.light(LIGHT_QUERY) == wire.LightState(level=250, seq=0)
    assert m.fan(FAN_QUERY) == wire.FanState(level=500, pm=145, duty=160, kick=True, seq=0)
    assert m.motor_power(MPWR_QUERY) == wire.MpwrState(on=True, ms=1200, dwell_ms=0, seq=0)
    assert m.motor_supply() == "on"


@pytest.mark.parametrize(
    "cmd,reply",
    [
        ("light", ""),
        ("light", "pm=3"),
        ("fan", "level=500"),
        ("fan", "pm=145 duty=160 kick=false"),
        ("fan", "level=500 pm=145 duty=160 kick=maybe"),
        ("mpwr", "ms=1 dwell_ms=2"),
        ("mpwr", "on=maybe ms=1 dwell_ms=2"),
        ("mpwr", "on=true dwell_ms=2"),
        ("mpwr", "on=true ms=1"),
    ],
)
def test_a_reply_missing_a_key_refuses_instead_of_reading_a_default(cmd, reply):
    replies = {cmd: reply, "mpwr": "on=true ms=1 dwell_ms=2"}
    m = _KvMachine(replies)
    m.motor_power(MPWR_QUERY)  # caches the supply as 'on', through the public surface
    if cmd == "mpwr":
        replies["mpwr"] = reply
    call = {"light": lambda: m.light(LIGHT_QUERY), "fan": lambda: m.fan(FAN_QUERY)}.get(cmd)
    if call is None:
        call = lambda: m.motor_power(MPWR_QUERY)
    with pytest.raises(ValueError, match=cmd):
        call()
    assert m.motor_supply() == "on"  # a refused reply must not overwrite a known supply with a guessed 'off' (#1677)


@pytest.mark.parametrize(
    "ev",
    [
        {"event": "motor_supply"},
        {"event": "motor_supply", "on": None},
        {"event": "motor_supply", "on": "true"},
        {"event": "motor_supply", "on": 1},
    ],
)
def test_a_motor_supply_event_without_a_bool_on_caches_unknown_not_off(ev):
    """#1677: a `motor_supply` event whose `on` is missing or not a bool says nothing measured: the cached supply goes unknown
    (None, as on link loss), never a guessed 'off' (or 'on' from a truthy string/int). It must not raise either: handle_event
    runs on the rx thread, where a raise would tear down the socket."""
    m = _KvMachine({"mpwr": "on=true ms=1 dwell_ms=2"})
    m.motor_power(MPWR_QUERY)  # caches the supply as 'on', through the public surface
    m.handle_event(ev)
    assert m.motor_supply() is None


def test_a_motor_supply_event_with_a_bool_on_still_caches_it():
    m = _KvMachine({"mpwr": "on=true ms=1 dwell_ms=2"})
    m.handle_event({"event": "motor_supply", "on": True})
    assert m.motor_supply() == "on"
    m.handle_event({"event": "motor_supply", "on": False})
    assert m.motor_supply() == "off"


def test_a_refused_motor_reply_does_not_cache_off():
    """The dangerous default (#1677): a reply with no `on` key cached the supply as 'off', which the power rules then read as a
    measured off. It stays unknown (None here, nothing said yet)."""
    m = _KvMachine({"mpwr": "ms=1 dwell_ms=2"})
    with pytest.raises(ValueError, match="mpwr"):
        m.motor_power(MPWR_ON)
    assert m.motor_supply() is None
