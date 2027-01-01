"""The page's refused-command fixtures, produced by the host's own refusal builder (hwc/serve/verbtable.py refusal), never written by
hand: `tests/fixtures/refusals.json` is `build()`'s output. tests/test_refusal_fixture.py fails when the file drifts from the host;
`sh tools/regen.sh` rewrites it."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # run as a script, the host package is found from the repo root
from host.contract.verbtable import VERBS as verbs

FIXTURE = ROOT / "tests/fixtures/refusals.json"
PAGE = "page-1"

# (command as the page sends it, the host's words for its refusal)
CASES = [
    ({"type": "power", "action": "enable", "ask": 1}, "enable: the drives are not zeroed"),
    ({"type": "power", "action": "release", "ask": 2}, "release: the drives are moving"),
    ({"type": "power", "action": "reboot", "leg": 2, "ask": 3}, "reboot: leg 2's drive is on"),
    ({"type": "power", "action": "reboot", "leg": 1, "ask": 4}, "dropped: a Release came after it"),
    ({"type": "power", "action": "reboot", "leg": 4, "ask": 9}, "reboot: leg 4's drive is on"),
    ({"type": "claim", "action": "take", "who": "bench", "ask": 5}, "claim: another page holds the lease"),
    ({"type": "claim", "who": "bench", "ask": 6}, "claim: refused"),
    ({"type": "mode", "mode": "move", "ask": 7}, "mode: not while the machine is held"),
    ({"type": "stream", "target": [0, 0, 0, 0, 0, 0], "ask": 8}, "stream: not in a stream mode"),
]


def build() -> list[dict]:
    """Each case: the command, and the refusal the host sends for it."""
    return [{"msg": msg, "refusal": verbs.refusal(msg, why, PAGE, "real")} for msg, why in CASES]


def generated() -> dict[str, str]:
    """The fixture (tools/regen.py writes it and judges it stale)."""
    return {str(FIXTURE.relative_to(ROOT)): json.dumps(build(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"}
