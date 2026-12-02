"""The page's refused-command fixtures, produced by the host's own refusal builder (host/contract/verbs.py refusal), never written by
hand: `tests/fixtures/refusals.json` is `build()`'s output. tests/test_refusal_fixture.py fails when the file drifts from the host;
`uv run python tests/refusal_fixture.py` rewrites it."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # run as a script, the host package is found from the repo root
from host.contract import verbs
FIXTURE = ROOT / "tests/fixtures/refusals.json"
PAGE = "page-1"

# (command as the page sends it, the host's words for its refusal)
CASES = [
    ({"type": "power", "action": "enable"}, "enable: the drives are not zeroed"),
    ({"type": "power", "action": "release"}, "release: the drives are moving"),
    ({"type": "power", "action": "reboot", "leg": 2}, "reboot: leg 2's drive is on"),
    ({"type": "power", "action": "reboot", "leg": 1}, "dropped: a Release came after it"),
    ({"type": "claim", "action": "take", "who": "bench"}, "claim: another page holds the lease"),
    ({"type": "claim", "who": "bench"}, "claim: refused"),
    ({"type": "mode", "mode": "move"}, "mode: not while the machine is held"),
    ({"type": "stream", "target": [0, 0, 0, 0, 0, 0]}, "stream: not in a stream mode"),
]


def build() -> list[dict]:
    """Each case: the command, and the refusal the host sends for it."""
    return [{"msg": msg, "refusal": verbs.refusal(msg, why, PAGE, "real")} for msg, why in CASES]


if __name__ == "__main__":
    FIXTURE.write_text(json.dumps(build(), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {FIXTURE.relative_to(ROOT)}", file=sys.stderr)
