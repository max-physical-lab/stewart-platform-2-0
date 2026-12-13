"""Who holds the lease, as a cold agent is told it (#840): in `status` and every command's state (host/client/digest.py `way_out`) and in the refusal
of the verb it typed (host/client/trials.py `claim_for`)."""

from typing import cast

import pytest

from host.base.refused import Refused
from host.client import trials
from host.client.api import Client
from host.client.digest import digest


def _frame() -> dict:
    """A frame of an idle machine that is on: what `digest` reads."""
    power = {"state": "on", "drives": ["on"] * 6, "fault": None, "next": []}
    return {"t": 1.0, "driver": None, "lease": {}, "host": {"mode": "idle", "pose": [0.0] * 6, "power": power}}


def test_who_holds_the_lease_what_it_runs_and_the_way_past_it_are_said_while_another_page_does():
    """#840: an agent told "another page (#18) has control" could not see in `status` who that was, what it ran or how to get past it."""
    f = _frame()
    f["lease"] = {"holder": 18, "who": "run long-sweep", "ttl": 4.6}
    said = digest(f)["lease"]
    assert "page #18 running `run long-sweep`" in said and said.endswith("wait for it") and "`" not in said.split(": ", 1)[1]  # (nothing to stop)
    f["host"]["mode"] = "balance"
    assert "`power stop`" in digest(f)["lease"]
    f["host"]["script"] = {"name": "routine", "routine": "long-sweep"}
    assert "`stop-script`" in digest(f)["lease"]  # (a script runs: its own stop is the way)
    assert "lease" not in digest(f, me=18)  # (my own)
    f["lease"] = {"holder": 18, "who": None, "ttl": 0.0}
    assert "lease" not in digest(f)  # (lapsed: any claim takes it)


def test_a_refused_claim_is_the_refusal_of_the_verb_that_was_typed_and_says_the_way_past():
    """#840: a refused `move` answered `re: claim`, a word the agent had not typed."""
    f = _frame()
    f["lease"] = {"holder": 18, "who": "run long-sweep", "ttl": 4.6}

    class Held:
        you = 21
        doing = ""

        def claim(self, timeout=5.0):
            raise Refused("another page (#18) has control", re="claim")

        def frame(self, fresh=False, timeout=5.0):
            return f

    held = Held()
    with pytest.raises(Refused) as e:
        trials.claim_for(cast(Client, held), "move", 5.0, "move")
    assert e.value.re == "move" and held.doing == "move"
    assert str(e.value).startswith("another page (#18) has control; page #18 running `run long-sweep` holds the lease")
