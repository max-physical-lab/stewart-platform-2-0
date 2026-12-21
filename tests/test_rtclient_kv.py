"""#1677: the daemon's kv replies to `light`/`fan`/`mpwr` (`RtMachine._kv` callers) must carry every key they are read for.

A reply missing a key (daemon/hub skew) used to read as a measured default: lamp and fan level 0, the motor supply cached as
'off'. Now a missing or unparsable key refuses with ValueError (the path a malformed number already took), and a refused motor-power
reply leaves the cached supply as it was. No daemon: the machine's `_call_rpc` is stubbed with the reply text under test.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from host.link import wire
from host.link.calmodel import IDENTITY
from host.rtclient.env import Binary
from host.rtclient.machine import RtMachine


def _machine(replies: dict[str, str]) -> RtMachine:
    m = RtMachine("stub", IDENTITY, Binary("env", Path("/nonexistent/sp2-daemon"), present=False))
    cast(Any, m)._call_rpc = lambda cmd, params=None: replies[cmd]
    return m


def test_complete_replies_read_as_they_did():
    m = _machine(
        {
            "light": "level=250",
            "fan": "level=500 pm=145 duty=160 kick=true",
            "mpwr": "on=true ms=1200 dwell_ms=0",
        }
    )
    assert m.light(wire.LIGHT_QUERY) == wire.LightState(level=250, seq=0)
    assert m.fan(wire.FAN_QUERY) == wire.FanState(level=500, pm=145, duty=160, kick=True, seq=0)
    assert m.motor_power(wire.MPWR_QUERY) == wire.MpwrState(on=True, ms=1200, dwell_ms=0, seq=0)
    assert m.motor_supply() == "on"


@pytest.mark.parametrize(
    "cmd,reply,keys",
    [
        ("light", "", ("level",)),
        ("light", "pm=3", ("level",)),
        ("fan", "level=500", ("pm", "duty", "kick")),
        ("fan", "pm=145 duty=160 kick=false", ("level",)),
        ("fan", "level=500 pm=145 duty=160 kick=maybe", ("kick",)),
        ("mpwr", "ms=1 dwell_ms=2", ("on",)),
        ("mpwr", "on=maybe ms=1 dwell_ms=2", ("on",)),
        ("mpwr", "on=true dwell_ms=2", ("ms",)),
        ("mpwr", "on=true ms=1", ("dwell_ms",)),
    ],
)
def test_a_reply_missing_a_key_refuses_instead_of_reading_a_default(cmd, reply, keys):
    m = _machine({cmd: reply})
    m._motor_supply = "on"  # a supply already known: a refused reply must not overwrite it with a guessed 'off' (#1677)
    call = {"light": lambda: m.light(wire.LIGHT_QUERY), "fan": lambda: m.fan(wire.FAN_QUERY)}.get(cmd)
    if call is None:
        call = lambda: m.motor_power(wire.MPWR_QUERY)
    with pytest.raises(ValueError, match=cmd):
        call()
    assert m.motor_supply() == "on"


def test_a_refused_motor_reply_does_not_cache_off():
    """The dangerous default (#1677): a reply with no `on` key cached the supply as 'off', which the power rules then read as a
    measured off. It stays unknown (None here, nothing said yet)."""
    m = _machine({"mpwr": "ms=1 dwell_ms=2"})
    with pytest.raises(ValueError, match="mpwr"):
        m.motor_power(wire.MPWR_ON)
    assert m.motor_supply() is None
