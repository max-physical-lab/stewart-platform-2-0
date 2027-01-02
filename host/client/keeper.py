"""Have the bench for a while: `python -m host.client.keeper [--why W] [--id NAME] [--scope motion] [--hub real] [-- CMD ...]`, what `jobdesk real` runs.

hwc.client.keeper over the platform's hold (host/session/holding.py); a hold let go is wound down by the hub's idle park (`Keeper.wind_down`
there). A hold that runs out is a fault (#953): the hub holds power where the
machine stands and says so. `--scope motion`: what runs under the hold may send the motion, observe and routine verbs only (the verb table's `scope`). With a
command it runs it with SP2_HOLD set; without one it prints the id to export and holds for `--for`, or until it is stopped (cancel its task) or 10 min pass with
no command of the holder's."""

from __future__ import annotations

import sys

from core import paths
from host.client import api
from host.session.holding import HOLDS as holding
from hwc.client import keeper as shared


class Keeper(shared.Keeper):
    def connect(self) -> api.Client:
        return api.Client(self.url, who=self.who)


def main(argv: list[str] | None = None) -> int:
    return shared.main(
        argv,
        Keeper,
        prog="python -m host.client.keeper",
        description=__doc__,
        env=holding.env,
        who_env="SP2_WHO",
        url=paths.url,
        hub="real",
        hub_help="a hub's name in deploy/ops.json, or its URL",
    )


if __name__ == "__main__":
    sys.exit(main())
