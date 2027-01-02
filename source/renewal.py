"""The small tables a SIM runs stale while they are measured again (source/assetsfresh.py CHEAP: delivery JSON, ball lag JSON).
Measuring takes minutes and a switch seconds, so a simulated machine takes the previous table at once and the new one replaces it when
done; a REAL machine never does."""

from __future__ import annotations

import os
import subprocess
import sys

from core import paths

STALE_OK = "SP2_STALE_TABLES"
SAID = "timing table being renewed"


def kind_of(machine: str) -> str:
    """`emu` or `real` of a service's SP2_MACHINE (unset: emu, as deploy/hooks/launch.sh starts it)."""
    return machine.partition(":")[0] or "emu"


def allow_stale(kind: str) -> None:
    """A hub says which machine it is, once; its child processes inherit it."""
    if kind == "emu":
        os.environ[STALE_OK] = "1"
    else:
        os.environ.pop(STALE_OK, None)


def stale_ok() -> bool:
    return os.environ.get(STALE_OK) == "1"


def start() -> None:
    """tools/renew.py on this checkout, detached and niced; it returns at once."""
    log = paths.state_dir() / "logs" / "renew.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a") as out:
        subprocess.Popen(
            ["nice", "-n", "10", sys.executable, "-m", "tools.renew"],
            cwd=paths.ROOT,
            env={k: v for k, v in os.environ.items() if k != STALE_OK},
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            start_new_session=True,
        )
