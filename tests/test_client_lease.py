"""Who holds the lease, as a cold agent is told it (#840): in `status` and every command's state (host/client/digest.py `way_out`) and in the refusal
of the verb it typed (hwc.client.api `claim_for`, with the platform client's `busy` and `way_out`)."""

from typing import cast

import pytest

from hwc.client.api import claim_for
from hwc.serve.refused import Refused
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
    assert (
        "another page (#18, `run long-sweep`) holds" in said and "`" not in said.split(": ", 1)[1]
    )  # (nothing to stop)
    assert said.endswith("its lease lapses in 4.6 s unless renewed (a command of yours waits that out)")
    f["host"]["mode"] = "balance"
    assert "`power stop`" in digest(f)["lease"]
    f["host"]["script"] = {"name": "routine", "routine": "long-sweep"}
    assert "`stop-script` (any page may send it" in digest(f)["lease"]  # (it ends another's, #1135)
    assert "`stop-script`" in digest(f)["lease"]  # (a script runs: its own stop is the way)
    assert "lease" not in digest(f, me=18)  # (my own)
    f["lease"] = {"holder": 18, "who": None, "ttl": 0.0}
    assert "lease" not in digest(f)  # (lapsed: any claim takes it)


def test_a_running_scripts_holder_message_says_who_how_long_and_what_stopping_costs():
    """#1156: 3 of 3 cold agents waited out a routine: nothing said the holder might be their own earlier command, nor that they may stop it."""
    f = _frame()
    f["lease"] = {"holder": 6, "who": "8e467b85", "ttl": 4.6}
    f["host"]["script"] = {"label": "tour", "T": 130.0, "elapsed": 5.0}
    said = digest(f)["lease"]
    assert (
        "an earlier command of yours that still runs is such a page" in said and "tour is running, 125 s left" in said
    )
    assert "any page may send it; the plate brakes and holds, the rest of that script is not run" in said


@pytest.mark.parametrize(
    ("mine", "head"), [("8e467b85", "holder: your own client"), ("5c0ffee1", "holder: another client")]
)
def test_the_holder_line_says_whose_it_is_and_what_is_safe_to_do(mine, head):
    """#1156 again: three relay agents saw the holder's id in their own paths and could not tell whether the lease was theirs: it is told, not compared."""
    f = _frame()
    f["lease"] = {"holder": 6, "who": "8e467b85", "ttl": 4.6}
    f["host"]["script"] = {"label": "tour", "T": 130.0, "elapsed": 5.0}
    said = digest(f, mine=mine)["lease"]
    assert said.startswith(head) and "started 5 s ago" in said and "`stop-script`" in said and "`wait idle`" in said, (
        said
    )
    own = mine == "8e467b85"
    assert ("it is yours" in said) == own and ("ends their run" in said) == (not own), said
    assert own == ("8e467b85" not in said), "their name is given; your own needs none"


def test_a_refused_claim_is_the_refusal_of_the_verb_that_was_typed_and_says_the_way_past():
    """#840: a refused `move` answered `re: claim`, a word the agent had not typed."""
    f = _frame()
    f["lease"] = {"holder": 18, "who": "run long-sweep", "ttl": 4.6}

    class Held:
        you = 21
        who = None
        doing = ""
        busy, way_out = Client.busy, Client.way_out

        def claim(self, timeout=5.0):
            raise Refused("another page (#18) has control", re="claim")

        def frame(self, fresh=False, timeout=5.0):
            return f

        def wait_for(self, pred, timeout=20.0):
            return pred(f)  # (it renews: the lease never lapses)

    held = Held()
    with pytest.raises(Refused) as e:
        claim_for(cast(Client, held), "move", 5.0, "move")
    assert e.value.re == "move" and held.doing == "move"
    assert str(e.value).startswith(
        "another page (#18) has control; another page (#18, `run long-sweep`) holds the lease"
    )


class _Holder:
    """A client whose first claim another page's lease refuses; `lapses`: that page renews no more."""

    busy, way_out = Client.busy, Client.way_out

    def __init__(self, lapses: bool, script: dict | None = None):
        self.you, self.who, self.doing, self.claims, self.waited, self.lapses = 21, None, "", 0, [], lapses
        self.f = _frame()
        self.f["lease"] = {"holder": 6, "who": "run long-sweep", "ttl": 1.4}
        self.f["host"]["script"] = script

    def claim(self, timeout=5.0):
        self.claims += 1
        if self.f["lease"]["ttl"]:
            raise Refused("another page (#6) has control", re="claim")

    def frame(self, fresh=False, timeout=5.0):
        return self.f

    def wait_for(self, pred, timeout=20.0):
        self.waited.append(timeout)
        if self.lapses:
            self.f["lease"]["ttl"] = 0.0
        return pred(self.f)


def test_a_command_waits_out_the_lease_of_a_holder_that_drives_nothing_and_stopped_renewing():
    """agentbench recover-busy: a `run` that had let go kept `move` refused until its lease lapsed, and the agent slept 15 s."""
    lapsing = _Holder(lapses=True)
    claim_for(cast(Client, lapsing), "move", 5.0, "move")
    assert lapsing.claims == 2 and lapsing.waited == [pytest.approx(1.9)]
    renewing = _Holder(lapses=False)
    with pytest.raises(Refused) as e:
        claim_for(cast(Client, renewing), "move", 5.0, "move")
    assert renewing.claims == 1 and e.value.re == "move"
    driving = _Holder(lapses=True, script={"name": "routine", "routine": "long-sweep"})
    with pytest.raises(Refused, match="stop-script"):
        claim_for(cast(Client, driving), "move", 5.0, "move")
    assert driving.claims == 1 and driving.waited == []  # (a script runs: refused at once)
