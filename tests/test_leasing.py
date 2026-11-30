"""host/leasing.py: one lease model for the sim and the real machine, through each session's admit (host/policy.py, host/served/realcmd.py)
with fake sessions: no plant, no server."""

from types import SimpleNamespace

import pytest
from hwc.serve.lease import LEASE, Lease

from host import leasing, policy
from host.served import realcmd
from host.link.linkio import Clock as LinkClock
from host.verbs import policy_for


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


def _live(kind: str, paused: bool = False):
    out: list = []
    lease = Lease(policy_for(kind), clock=Clock())
    gate = SimpleNamespace(paused=paused, pause=lambda on: None)
    return SimpleNamespace(_out=out.append, lease=lease, gate=gate, still=None, absent=False, spec=SimpleNamespace(kind=kind),
                           policy=policy_for(kind), session=SimpleNamespace(clock=LinkClock())), out


def _admit(kind):
    return policy.admit if kind == "sim" else realcmd.admit


def _req(role=None, origin: str | None = "http://h:8710", host="h:8710"):
    return SimpleNamespace(headers={} if origin is None else {"Origin": origin}, host=host, query={} if role is None else {"role": role})


@pytest.mark.parametrize("kind", ["sim", "emu", "real"])
def test_first_command_takes_a_free_lease_and_another_page_is_refused(kind):
    live, out = _live(kind)
    admit = _admit(kind)
    mode = {"type": "mode", "mode": "idle"}
    assert admit(live, mode, 7) is True  # nobody holds it: taken (and the hub gives page 7 the lease)
    live.lease.take(7, mode)
    assert admit(live, mode, 8) is False
    assert out[-1]["to"] == 8 and out[-1]["re"] == "mode" and "page #7" in out[-1]["message"] and "has control" in out[-1]["message"]
    assert admit(live, {"type": "power", "action": "stop"}, 8) is True  # Stop and a script's Stop: every page's
    assert admit(live, {"type": "stopScript"}, 8) is True
    assert admit(live, {"type": "power", "action": "release"}, 8) is False  # Release: the holder's (guarded on every kind)
    assert admit(live, {"type": "claim", "who": "bench script " * 9}, 7) == "claimed"
    assert leasing.lease_frame(live) == {"holder": 7, "who": ("bench script " * 9)[:leasing.WHO_MAX], "ttl": LEASE}
    assert "(bench script" in leasing.not_leading(live, mode)


@pytest.mark.parametrize("kind", ["sim", "real"])
def test_lapsed_lease_is_taken_by_a_claim_only(kind, monkeypatch):
    live, out = _live(kind)
    admit, mode = _admit(kind), {"type": "mode", "mode": "idle"}
    live.lease.take(7, mode)
    live.lease.clock.t += LEASE + 0.1
    assert leasing.STRICT_TAKEOVER is True  # P1.6 (D10): only a claim takes a lapsed lease
    assert admit(live, mode, 8) is False and admit(live, {"type": "claim"}, 8) == "claimed"
    monkeypatch.setattr(leasing, "STRICT_TAKEOVER", False)  # P1.3's transition: a lapsed lease was any page's next command
    assert admit(live, mode, 9) is True


def test_force_needs_hand_on_plate_and_a_person():
    for kind in ("sim", "emu", "real"):
        live, out = _live(kind)
        admit = _admit(kind)
        rel = {"type": "power", "action": "release", "force": True}
        assert admit(live, rel, 7) is False and out[-1].get("code") == "needs_force_confirm"
        assert admit(live, {**rel, "hand_on_plate": True}, 7) is False and out[-1].get("code") == "force_human_only"
        leasing.on_page(live.lease)(7, _req("gui"))
        assert leasing.role(live, 7) == "gui" and admit(live, {**rel, "hand_on_plate": True}, 7) is True
        assert admit(live, {"type": "power", "action": "release"}, 9) is True  # a plain release: the guard's (powerrules), not this


def test_gui_role_needs_its_own_origin():
    lease = Lease(policy_for("real"))
    seen, live = leasing.on_page(lease), SimpleNamespace(lease=lease)
    for page, req, role in ((1, _req("gui"), "gui"), (2, _req("gui", origin=None), "agent"), (3, _req("gui", origin="http://evil:1"), "agent"),
                            (4, _req(None), "agent"), (5, _req("agent"), "agent")):
        seen(page, req)
        assert leasing.role(live, page) == role, page
    seen(1, None)  # left
    assert leasing.role(live, 1) == "agent" and leasing.role(live, 99) == "agent"


def test_take_is_a_persons_and_hands_the_lease_over():
    for kind in ("sim", "real"):
        live, out = _live(kind)
        admit = _admit(kind)
        live.lease.take(7, {"type": "mode", "mode": "idle"})  # a script holds it and renews it
        take = {"type": "claim", "action": "take", "who": "max"}
        assert admit(live, take, 8) is False and out[-1].get("code") == "take_gui_only"
        assert live.lease.holder == 7
        leasing.on_page(live.lease)(8, _req("gui"))
        assert admit(live, take, 8) == "claimed" and live.lease.holder == 8 and leasing.who(live, 8) == "max"
        assert admit(live, {"type": "claim", "action": "grab"}, 8) is False and "no action" in out[-1]["message"]


def test_sim_claim_while_paused_is_taken():
    live, out = _live("sim", paused=True)
    assert policy.admit(live, {"type": "claim"}, 4) == "claimed"  # D18: a claim moves nothing
    assert policy.admit(live, {"type": "mode", "mode": "idle"}, 4) is False and "paused" in out[-1]["message"]
