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
