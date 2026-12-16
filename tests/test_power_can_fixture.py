"""The reboot rows and the host's give-up time, pinned for the page's tests (tests/control_busy_commands.test.mjs, control_inflight.test.mjs).

tests/power_can_reboot.json: the wire value of frame.power_can.reboot for the reboot states the page must read (the rows a Reboot press
waits on). The host's rules produce it (host/safety/powerrules.py can_all, host/session/hostframe.py power_can), so the page is pinned to
the real encoding and not to a hand-made row.
tests/host_timeouts.json: the host's reboot give-up in ms (host/safety/recover.py TIMEOUT): the page's reboot wait must outlast it.
Regenerate after a rule or timeout change: sh tools/regen.sh
"""

import json
from pathlib import Path

from host.safety import powerrules as R
from host.safety import recover
from host.safety.powerrules import Ctx, View
from host.session.hostframe import power_can
from host.link.wiremsg import QOK_ALL

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "power_can_reboot.json"
TIMEOUTS = ROOT / "tests" / "host_timeouts.json"
ALL_OFF = ("off",) * 6

# each case: the machine's view (the rules' own fields) and the name of what it shows
CASES = [
    (
        "leg 2 disabled, angle unknown: the one leg a reboot takes",
        dict(state="off", drives=ALL_OFF, qok=QOK_ALL & ~(1 << 2)),
    ),
    ("legs 2 and 3 disabled, angles unknown", dict(state="off", drives=ALL_OFF, qok=QOK_ALL & ~(1 << 2) & ~(1 << 3))),
    ("leg 2 booted, leg 3 still unknown", dict(state="off", drives=ALL_OFF, qok=QOK_ALL & ~(1 << 3))),
    ("every angle known: the last leg has booted", dict(state="off", drives=ALL_OFF, qok=QOK_ALL)),
    (
        "leg 2 unknown but its drive is on (fault): not a reboot leg",
        dict(state="fault", drives=("off", "off", "on", "off", "off", "off"), qok=QOK_ALL & ~(1 << 2)),
    ),
    (
        "leg 2 unknown while the machine is on: the reboot is not allowed",
        dict(state="on", drives=("on",) * 6, qok=QOK_ALL & ~(1 << 2)),
    ),
]


def row(view: dict) -> object:
    """The wire row (frame.power_can.reboot) the host sends for this view."""
    return power_can(
        R.can_all(
            View(state=view["state"], drives=tuple(view["drives"]), qok=view["qok"]), Ctx("real", R.PLATFORM, leg=0)
        )
    )["reboot"]


def rows() -> list[dict]:
    return [
        {"name": name, "view": dict(view, drives=list(view["drives"])), "reboot": row(view)} for name, view in CASES
    ]


def timeouts() -> dict:
    return {"recover_timeout_ms": round(recover.TIMEOUT * 1000)}


def test_the_fixture_has_the_three_shapes_a_press_meets():
    shapes = [c["reboot"] for c in rows()]
    assert {"legs": [2]} in shapes and "nothing_to_reboot" in shapes and "state_not_allowed" in shapes


def generated() -> dict[str, str]:
    """The two files (tools/regen.py writes them and judges them stale)."""
    return {
        str(FIXTURE.relative_to(ROOT)): json.dumps(rows(), indent=2) + "\n",
        str(TIMEOUTS.relative_to(ROOT)): json.dumps(timeouts(), indent=2) + "\n",
    }
