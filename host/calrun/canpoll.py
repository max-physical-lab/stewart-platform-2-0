"""The CAN poll of bring-up step 1 (docs/bringup.md §1): a Machine's status read several times over a short window.

Lives in host, not ident: the host's calibration record (host/calrun/calrecord.py) runs it on the hub's machine, and ident's analyser
(ident/step_can.py) reads the evidence it returns. Written against the Machine protocol (host/machine/machine.py), so the real machine's object
and the simulated one go in alike.
"""

from __future__ import annotations

import numpy as np

STILL_DEG = 0.05  # deg: a still machine's encoders repeat within this over the poll (the still test and the recorder's rest wait)


def poll_can(machine, wait, seconds: float = 0.5, polls: int = 6, **extra) -> dict:
    """Poll a Machine's status `polls` times over `seconds` (wait(dt): let time pass): the evidence of `analyse_can`."""
    out = []
    for _ in range(polls):
        st = machine.status()
        out.append(
            {
                "t": np.asarray(st.t).tolist(),
                "q": np.asarray(st.q).tolist(),
                "state": st.state,
                "drives": list(st.drives),
                "fault": st.fault,
            }
        )
        wait(seconds / polls)
    return {"polls": out, **extra}
