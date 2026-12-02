"""The power-state vocabulary, pinned three ways: the firmware's enum (firmware/g474/core/fw_core.h), the host's one tuple
(host/safety/powerrules.py POWER_STATES, which the emulator reports from), and the page's copy: tests/power_states.json, read by
web/control/gate/powerstate.js (tests/control_powerstate.test.mjs). Regenerate: uv run python -m tests.test_power_states."""

from __future__ import annotations

import json
import re
from pathlib import Path

from host.link.wiremsg import POWER_STATES
from host.safety.powerrules import STATES

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "power_states.json"


def fixture() -> dict:
    return {"states": list(POWER_STATES), "guards": {k: list(v) for k, v in STATES.items()}}


def test_the_host_tuple_is_the_firmware_enum_in_its_order():
    src = (ROOT / "firmware" / "g474" / "core" / "fw_core.h").read_text()
    m = re.search(r"typedef enum \{([^}]*)\} fw_state;", src)
    assert m is not None, "fw_state enum not found in fw_core.h"
    body = m.group(1)
    names = [n.strip().removeprefix("FW_").lower() for n in body.split(",") if n.strip()]
    assert tuple(names) == POWER_STATES


def test_the_emulator_reports_the_host_vocabulary_not_its_own_list():
    src = (ROOT / "host" / "emu" / "world.py").read_text()
    assert 'POWER_STATES[st["state"]]' in src, "the emulator's state names come from POWER_STATES"
    assert '"booting", "off"' not in src, "no second copy of the state names in the emulator"


def test_every_guard_names_only_host_states():
    for action, states in STATES.items():
        assert set(states) <= set(POWER_STATES), action


def test_the_page_fixture_is_current():
    assert json.loads(FIXTURE.read_text()) == fixture(), "regenerate: uv run python -m tests.test_power_states"


if __name__ == "__main__":
    FIXTURE.write_text(json.dumps(fixture(), indent=2) + "\n")
