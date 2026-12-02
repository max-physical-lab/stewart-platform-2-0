"""The host's refusals to the page, checked where the page reads them. tests/fixtures/refusals.json is produced by the host's own refusal
builder (tests/refusal_fixture.py): it must match what the host builds now (no drift), every refusal must pass the schema's `refusal`
definition, and each ask must be ended by a key the refusal carries: a power or claim action names it, a reboot names its leg."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import refusal_fixture
from host.contract import verbs

PAGE = refusal_fixture.PAGE

SCHEMA = json.loads((ROOT / "host/schema/page.schema.json").read_text())
COMMITTED = json.loads(refusal_fixture.FIXTURE.read_text(encoding="utf-8"))


def test_the_committed_fixture_is_the_host_output():
    assert COMMITTED == refusal_fixture.build(), "tests/fixtures/refusals.json drifted: run `uv run python tests/refusal_fixture.py`"


@pytest.mark.parametrize("case", COMMITTED, ids=lambda c: json.dumps(c["msg"], sort_keys=True))
def test_each_refusal_passes_the_schema(case):
    v = Draft202012Validator({"$defs": SCHEMA["$defs"], "$ref": "#/$defs/refusal"})
    assert [e.message for e in v.iter_errors(case["refusal"])] == []


@pytest.mark.parametrize("case", COMMITTED, ids=lambda c: json.dumps(c["msg"], sort_keys=True))
def test_the_routing_keys_are_the_commands(case):
    msg, r = case["msg"], case["refusal"]
    if "action" in msg:
        assert r["action"] == msg["action"], "the page ends the ask by type.action"
    if msg["type"] == "power" and msg.get("action") == "reboot":
        assert r["leg"] == msg["leg"], "a reboot names its leg: the page ends power.reboot.<leg>"
    assert r["re"] == msg["type"]


def test_a_dropped_reboot_refusal_names_its_leg():
    dropped = next(c for c in COMMITTED if c["msg"].get("leg") == 1 and "dropped" in c["refusal"]["message"])
    assert dropped["refusal"]["leg"] == 1


@pytest.mark.parametrize("case", COMMITTED, ids=lambda c: json.dumps(c["msg"], sort_keys=True))
def test_the_ask_is_echoed(case):
    assert case["refusal"].get("ask") == case["msg"]["ask"], "a refusal echoes the sequence of the ask it answers (stale refusals end nothing)"


# the page's values are not trusted: a malformed routing key is left out of the refusal, never echoed (the schema would refuse it)
@pytest.mark.parametrize("bad_leg", [6, "2", None, True, -1, [2]])
def test_a_malformed_leg_is_not_echoed(bad_leg):
    r = verbs.refusal({"type": "power", "action": "reboot", "leg": bad_leg, "ask": 3}, "x", PAGE, "real")
    assert "leg" not in r and r["ask"] == 3


@pytest.mark.parametrize("bad_action", [5, ["x"], None, {"a": 1}])
def test_a_malformed_action_is_not_echoed(bad_action):
    r = verbs.refusal({"type": "power", "action": bad_action, "ask": 3}, "x", PAGE, "real")
    assert "action" not in r


@pytest.mark.parametrize("bad_ask", [0, -4, "7", None, True, 1.5, [1]])
def test_a_malformed_ask_is_not_echoed(bad_ask):
    r = verbs.refusal({"type": "power", "action": "enable", "ask": bad_ask}, "x", PAGE, "real")
    assert "ask" not in r


def test_an_old_host_message_without_ask_still_refuses_validly():
    r = verbs.refusal({"type": "power", "action": "enable"}, "x", PAGE, "real")
    assert "ask" not in r
    Draft202012Validator({"$defs": SCHEMA["$defs"], "$ref": "#/$defs/refusal"}).validate(r)
