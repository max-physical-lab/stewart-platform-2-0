"""This machine's bench hold (hwc.serve.control.hold): where the record is, the variable that names the holder and the words the operator types.

`python -m host.session.holding check` is what the tools that work with the hub stopped (flashing the G474, a deploy) ask."""

from __future__ import annotations

import sys

from core import paths
from hwc.serve.control.hold import Holds
from hwc.serve.control.holdrecord import HoldWords

ENV = "SP2_HOLD"  # the holder's id, in the environment of what it runs

HOLDS = Holds(
    lambda: paths.state_dir(),
    ENV,
    HoldWords(
        queue="queue for it with `jobdesk real -- sh <script>`, or `jobdesk real --id NAME` for a window of your own (it returns once you hold the bench: then SP2_HOLD=NAME)",
        wider="`jobdesk real` without --scope",
        again=lambda hold_id: (
            f"Queue a new `jobdesk real` for when they are done; a window needs a new --id, `{hold_id}` is not granted again"
        ),
        ran_out="a hold on the bench ran out with its holder gone or silent: `park` parks it, `power release` lets it go",
        connects="`jobdesk real` does",
    ),
)

if __name__ == "__main__":
    sys.exit(HOLDS.main("python -m host.session.holding", sys.argv[1:]))
