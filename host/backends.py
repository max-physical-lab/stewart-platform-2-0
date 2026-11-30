"""Which machine and rig a verb's handler serves (P1.14b2: one handler per verb, the backend chosen here, by the live object alone).

`where(live)` is (machine, rig): a simulated live has no rig_kind (host/served/reallive.py sets it on a real one); a real live is on the crank-level
rig when its Engine is there (live.crank), else the platform. Handlers call this; nothing else decides a backend.
"""

from __future__ import annotations

from . import verbs

SIM = "sim"


def where(live) -> tuple[str, str]:
    if getattr(live, "rig_kind", None) is None:
        return SIM, verbs.PLATFORM
    return "real", verbs.CRANK if live.crank is not None else verbs.PLATFORM
