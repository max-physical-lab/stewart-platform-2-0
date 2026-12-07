"""The deploy gate: may this service be (re)started now? deploy/deploy-felix.sh asks it before staging and again before the switch;
deploy/install.sh asks it before (re)loading com.stewart2.real. One gate, one form:

    uv run python -m host.tools.deploygate <sim|real|camd> [--url U] [--force-human REASON]
    exit 0 ok | 2 refused

The gate (the rule for sim and real, the launchd query, the verdict codes, `--force-human`) is hw-console's, hwc/ops/deploygate.py, over this repo's
table (paths.endpoints()); this module adds the rule that is Stewart's: `camd`, the camera daemon, is refused while the real machine runs a
mode that watches the ball (its /api/deploy says `camera_in_use`). A name the table has but no rule covers is refused (`no_rule`)."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from typing import Any

from hwc.ops import deploygate as gate
from hwc.ops.deploygate import NOT_LOADED, OK, PID, QUERY_FAILED, REFUSED, LabelState, Verdict

from core import paths

__all__ = ["NOT_LOADED", "OK", "PID", "QUERY_FAILED", "REFUSED", "main", "parser", "verdict"]

PROG = "python -m host.tools.deploygate"


def _camd(info: Mapping[str, Any] | None, svc: str, label: LabelState | None) -> Verdict:
    if info is not None and info.get("camera_in_use"):
        return False, "camera_in_use", "the real machine is running a mode that watches the ball: stop it first"
    return True, "ok", "the camera is not in use by the real machine"


RULES: dict[str, gate.Rule] = {"camd": _camd}  # the policy that is this project's; sim and real are hwc's


def verdict(info: dict | None, svc: str, force_human: str | None, label: LabelState | None) -> Verdict:
    return gate.verdict(info, svc, force_human, label, paths.endpoints(), RULES)


def parser():
    return gate.parser(paths.endpoints(), PROG)


def main(argv: list[str]) -> int:
    return gate.main(argv, paths.endpoints(), RULES, PROG)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
