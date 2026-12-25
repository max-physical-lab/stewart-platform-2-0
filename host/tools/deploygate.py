"""The deploy gate: may this service be (re)started now? deploy/deploy-felix.sh asks it before staging and again before the switch;
deploy/install.sh asks it before (re)loading com.stewart2.real. One gate, one form:

    uv run python -m host.tools.deploygate <sim|real> [--url U] [--force-human REASON]
    exit 0 ok | 2 refused

The gate (the rule for sim and real, the launchd query, the verdict codes, `--force-human`) is hw-console's, hwc/ops/deploygate.py, over this repo's
table (paths.endpoints()). A name the table has but no rule covers is refused (`no_rule`): `camd` is one, it runs from Terminal out of
~/deploy/real and is never deployed or loaded into launchd (docs/entrypoints.md)."""

from __future__ import annotations

import sys

from hwc.ops import deploygate as gate
from hwc.ops.deploygate import NOT_LOADED, OK, PID, QUERY_FAILED, REFUSED, LabelState, Verdict

from core import paths

__all__ = ["NOT_LOADED", "OK", "PID", "QUERY_FAILED", "REFUSED", "main", "parser", "verdict"]

PROG = "python -m host.tools.deploygate"


def verdict(info: dict | None, svc: str, force_human: str | None, label: LabelState | None) -> Verdict:
    return gate.verdict(info, svc, force_human, label, paths.endpoints())


def parser():
    return gate.parser(paths.endpoints(), PROG)


def main(argv: list[str]) -> int:
    return gate.main(argv, paths.endpoints(), prog=PROG)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
