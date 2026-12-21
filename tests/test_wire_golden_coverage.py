"""Every WireMsg variant of rtcore/crates/sp2-core/src/wire/msg.rs has a golden frame in tests/fixtures/wire_frames.json
(driven by tests/test_wire_golden_frames.py and rtcore/crates/sp2-core/tests/wire_golden.rs), and every power action has one:
a new message type or action added on either side without a golden frame fails here instead of shipping unpinned."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GOLD = json.loads((ROOT / "tests/fixtures/wire_frames.json").read_text())
MSG_RS = (ROOT / "rtcore/crates/sp2-core/src/wire/msg.rs").read_text()


def test_every_wiremsg_variant_has_a_golden_frame():
    found = re.search(r"pub enum WireMsg \{(.*?)\n\}", MSG_RS, re.S)
    assert found is not None
    enum_body = found.group(1)
    variants = re.findall(r"^\s+(\w+)\(", enum_body, re.M)
    golden_types = {c["fields"]["type"] for c in GOLD["frames"]}
    assert {v.lower() for v in variants} == golden_types


def test_every_power_action_has_a_golden_frame():
    from host.link.wire import ACTIONS

    golden_actions = {c["fields"]["action"] for c in GOLD["frames"] if c["fields"]["type"] == "power"}
    assert golden_actions == set(ACTIONS)
