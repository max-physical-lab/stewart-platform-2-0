"""Which rig a verb's handler serves (one handler per verb, the backend chosen here, by the live object alone).

`rig_kind_of(live)` is the crank-level rig when the served machine's Engine is there (live.crank), else the platform. Handlers call this;
nothing else decides a backend.
"""

from __future__ import annotations

from host.contract import verbs


def rig_kind_of(live) -> str:
    return verbs.CRANK if live.crank is not None else verbs.PLATFORM
