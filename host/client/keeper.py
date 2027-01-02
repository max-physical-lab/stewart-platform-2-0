"""Have the bench for a while: `python -m host.client.keeper [--why W] [--id NAME] [--scope motion] [--hub real] [-- CMD ...]`, what `jobdesk real` runs.

hwc.client.keeper over the platform's hold (host/session/holding.py). A hold let go is wound down: the keeper asks the hub's idle park to do it now
(`park --after 0`, hwc/serve/machine/idlepark.py: the park pose, then released), not after its long wait. The hub is the one owner of that: a fault, a Stop with the
drives on or a refused park are not wound down, and the keeper prints why (`park.why_not`). A hold that runs out is a fault (#953): the hub holds power where the
machine stands and says so. `--scope motion`: what runs under the hold may send the motion, observe and routine verbs only (the verb table's `scope`). With a
command it runs it with SP2_HOLD set; without one it prints the id to export and holds for `--for`, or until it is stopped (cancel its task) or 10 min pass with
no command of the holder's."""

from __future__ import annotations

import sys

from core import paths
from host.client import api
from host.session.holding import HOLDS as holding
from hwc.client import keeper as shared
from hwc.client.keeper import say

ANSWER_S = 10.0  # s the wind-down waits for the hub's word: the next task of the bench waits for this process to end


class Keeper(shared.Keeper):
    def connect(self) -> api.Client:
        return api.Client(self.url, who=self.who)

    def wind_down(self) -> None:
        """Ask the idle park to wind the machine down now (`park --after 0`), and say what the hub answers: that it will, or why not. Without an
        answer it says that this is not known: the command stays in the hub's queue and outlives this connection (the verb table's `only_ends`)."""
        asked = False
        try:
            if self.client is None:
                self.client = self.connect()
            self.client.claim()
            if self.client.frame(fresh=True)["host"]["power"]["state"] == "off":
                say("the drives are off already: nothing to wind down")
                return
            asked = True
            park = self.client.ask({"type": "park", "after": 0}, ANSWER_S, stir=False)
        except api.Refused as e:
            say(f"the machine is NOT wound down: {e}")
        except Exception as e:  # noqa: BLE001 said, not swallowed: the hold has been let go
            say(
                f"it is NOT KNOWN whether the machine is wound down: the hub did not answer `park --after 0` ({type(e).__name__}: {e}). Behind a command "
                "that still runs there, it is taken once that ends, unless somebody else takes the machine first; else the idle park's own wait does it "
                "(`park` in the frames says which)"
                if asked
                else f"not asked to wind the machine down ({type(e).__name__}: {e}); the machine holds where it is until the idle park takes it (its own wait, `park` in the frames)"
            )
        else:
            why = park.get("why_not") if isinstance(park, dict) else None
            say(f"the machine is NOT wound down: {why}" if why else f"winding the machine down now (park: {park})")
        finally:
            self.close()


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
