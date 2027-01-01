"""This machine's command policy and lease (hwc.serve.control): what the verb table says of the real machine's kind.

- urgent: Stop and Release go around the queue, and what drove the machine before them is dropped (the rows' `drives`);
- coalesced: a page's stream target and its sliders' ranges request: only the latest waits;
- free: every page's whoever holds the lease (the verb table's `lease="free"`): Stop, a script's Stop, a throw's `preview`, the sliders'
  `ranges`, the reads; a Pause (not a Resume) is every page's too. A Release is not (host/safety/powerrules.py);
- refusals repeat a sim command's `action` (the page routes the answer by it)."""

from __future__ import annotations

import time

from hwc.serve.control.lease import Lease
from hwc.serve.policy import Policy

from host.contract.verbtable import VERBS
from host.session.holding import HOLDS

# The machine's (host/served/reallive.py), derived from the verb table (host/contract/verbtable.py): Stop and a script's Stop are every page's;
# `claim` takes or renews the lease (host/served/realcmd.py). emu and real share it.
REAL_POLICY = VERBS.policy_for("real")
CERTIFY_S = 120.0  # s one certification call's worker may say nothing before it is called stuck (its walk tells its progress: worker.CallFuture.answer; its trajectory's check, its way home: host/served/realscripts.py, each)


def new_lease(policy: Policy = REAL_POLICY, clock=time.monotonic, kind: str = "real") -> Lease:
    """A lease of the hub of `kind`: the verb table and the bench hold. A simulated machine is new at each open, so it forgets the hold it saw."""
    return Lease(policy, clock, table=VERBS, holds=HOLDS, hub=kind, fresh=kind == "emu")
