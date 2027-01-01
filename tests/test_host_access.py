"""Who reaches the host and who drives it (hwc.serve.access, hwc.serve.lease), and the commands
queue a flood cannot hold a Stop behind (hwc.serve.inbox), with this machine's table (host/session/policy.py). No session: these are the server's."""

from host.session.policy import new_lease
from hwc.serve.control import admission
from unittest import mock

from aiohttp.test_utils import make_mocked_request

from hwc.serve.access import ALLOW, Allow
from hwc.serve.inbox import CAP, Inbox
from hwc.serve.control.lease import LEASE

from host.contract.verbtable import VERBS as verbs

from host.server import make_app
from tests.livestub import live_stub

POLICY = verbs.policy_for("emu")  # the simulated hub's table (the real one's: the same rows less the simulated world)
IP = "100.118.39.104"  # felix's tailnet address
OSCAR = "100.79.106.79"


def _why(allow: Allow, host: str, peer: str, **headers) -> str | None:
    transport = mock.Mock()
    transport.get_extra_info.side_effect = lambda k, d=None: (peer, 50000) if k == "peername" else d
    hs = {"Host": host, **{k.replace("_", "-"): v for k, v in headers.items()}}
    return allow.why(make_mocked_request("GET", "/ws", headers=hs, transport=transport))


def _says(allow: Allow, host: str, peer: str, **headers) -> str:
    """The refusal's reason (_why's, which must be one)."""
    why = _why(allow, host, peer, **headers)
    assert why is not None
    return why


def test_this_computer_always_the_tailnet_only_as_listed():
    own, bound = Allow.parse(None), Allow.parse(OSCAR, IP)
    assert _why(own, "127.0.0.1:8710", "127.0.0.1") is None  # the local preview
    assert _why(own, "localhost:8731", "::1") is None  # felix-serve's ssh tunnel
    assert _why(bound, "localhost:8730", "127.0.0.1") is None
    assert _why(own, f"{IP}:8730", OSCAR) is not None  # not bound there: not this computer's name
    assert (
        _why(bound, f"{IP}:8730", IP, Origin=f"http://{IP}:8730") is None
    )  # felix by its own address (the deploy's check)
    assert _why(bound, f"{IP}:8730", OSCAR, Origin=f"http://{IP}:8730") is None  # listed
    assert _why(bound, f"{IP}:8730", f"::ffff:{OSCAR}") is None  # the same, mapped into IPv6
    assert "allow-list" in _says(bound, f"{IP}:8730", "100.100.1.2")  # another tailnet machine: not by being on it
    assert "allow-list" in _says(Allow.parse(None, IP), f"{IP}:8730", OSCAR)  # unset: this computer only
    assert _why(Allow.parse("100.64.0.0/10", IP), f"{IP}:8730", "100.100.1.2") is None  # a CIDR lists a range


def test_a_hub_lets_in_the_other_hubs_page_and_another_server_does_not():
    """host/server.py make_app wires hubs.siblings: the real hub (8731) takes the sim hub's page (8730) as its own (its socket, its
    lease, its GET answers: hwc.serve.control, hwc sibling_cors); the dev preview (8710) and an unlisted port do not."""
    page = {"Origin": "http://127.0.0.1:8730"}
    real = make_app(port=8731)[ALLOW]
    assert _why(real, "127.0.0.1:8731", "127.0.0.1", **page) is None
    assert real.own(make_mocked_request("GET", "/ws", headers={"Host": "127.0.0.1:8731", **page}))
    assert "is not this server's" in _says(make_app(port=8710)[ALLOW], "127.0.0.1:8710", "127.0.0.1", **page)
    assert "is not this server's" in _says(real, "127.0.0.1:8731", "127.0.0.1", Origin="http://127.0.0.1:9999")


def test_the_server_reads_sp2_allow_and_never_hwc_allow(monkeypatch):
    """host/server.py make_app passes its own variable: a peer is let in by SP2_ALLOW, and a HWC_ALLOW (hwc's default name) set
    in the environment lets nobody in."""
    monkeypatch.delenv("SP2_ALLOW", raising=False)
    monkeypatch.setenv("HWC_ALLOW", OSCAR)
    assert "allow-list" in _says(make_app()[ALLOW], "127.0.0.1:8710", OSCAR)  # only HWC_ALLOW names it: refused
    monkeypatch.setenv("SP2_ALLOW", OSCAR)
    assert _why(make_app()[ALLOW], "127.0.0.1:8710", OSCAR) is None  # SP2_ALLOW names it: allowed
    assert "allow-list" in _says(make_app()[ALLOW], "127.0.0.1:8710", "100.100.1.2")  # and only it


def test_names_and_origins_of_other_sites_are_refused():
    bound = Allow.parse(OSCAR, IP)
    assert "origin" in _says(bound, f"{IP}:8730", OSCAR, Origin="http://evil.example")  # another site's page
    assert "origin" in _says(bound, f"{IP}:8730", OSCAR, Origin="null")  # a sandboxed or file page
    assert "not this computer" in _says(bound, "rebound.example:8730", OSCAR)  # a DNS-rebound name
    assert "not a host name" in _says(bound, "[bad:8730", OSCAR)


def test_behind_tailscale_serve_the_login_or_the_forwarded_client_decides():
    name = "felix.tail8c391d.ts.net"
    a = Allow.parse(f"{name} MaxChen228@github {OSCAR}")
    page = dict(Origin=f"https://{name}")
    assert (
        _why(a, name, "127.0.0.1", Tailscale_User_Login="MaxChen228@github", X_Forwarded_For="100.1.2.3", **page)
        is None
    )
    assert _why(a, name, "127.0.0.1", X_Forwarded_For=OSCAR, **page) is None  # a tagged node: by its address
    assert "someone@github" in _says(
        a, name, "127.0.0.1", Tailscale_User_Login="someone@github", X_Forwarded_For="100.1.2.3", **page
    )
    assert (
        _why(a, "127.0.0.1:8730", "127.0.0.1", X_Forwarded_For="100.1.2.3") is not None
    )  # forwarded: not let in as local
    assert _why(a, "127.0.0.1:8730", "127.0.0.1") is None  # this computer's own


def test_one_page_drives_any_page_stops():
    now = [0.0]
    lease = new_lease(POLICY, clock=lambda: now[0])
    go = {"type": "mode", "mode": "move"}

    def admit(page, msg):  # host/server.py: refuses, then take once the session took it
        why = lease.refuses(page, msg)
        if why is None:
            lease.take(page, msg)
        return why

    assert lease.refuses(1, go) is None and lease.holder is None  # not taken by the session: takes nothing
    assert admit(1, go) is None and lease.holder == 1
    assert "#1" in (admit(2, {"type": "stream", "target": [0] * 6}) or "")  # another page's: refused, says whose
    for free in (
        {"type": "power", "action": "stop"},
        {"type": "stopScript"},
        {"type": "sim", "action": "pause", "on": True},
        {"type": "ranges", "pose": [0] * 6},
        {"type": "sim", "action": "preview"},
    ):
        assert admit(2, free) is None and lease.holder == 1  # every page's, and they take nothing
    assert admit(2, {"type": "sim", "action": "pause", "on": False}) is not None  # a Resume moves it
    assert admit(2, {"type": "power", "action": "enable"}) is not None
    assert admit(2, {"type": "power", "action": "release"}) is not None  # guarded on every kind: the holder's
    now[0] = LEASE + 0.1  # the holder silent past LEASE: the next page's
    assert admit(2, go) is None and lease.holder == 2
    lease.leave(2)  # its page closed
    assert lease.holder is None and admit(3, go) is None
    assert admit(4, [1]) is None and admit(4, {"type": ["x"]}) is None  # not commands: the session refuses them


def test_a_stop_jumps_the_queue_and_makes_the_driving_before_it_moot():
    box = Inbox(POLICY)
    assert box.put(1, {"type": "power", "action": "enable"}) == []
    assert box.put(1, {"type": "sim", "action": "timescale", "k": 2}) == []
    assert box.put(2, {"type": "ranges", "pose": [0] * 6}) == []
    assert box.put(1, {"type": "mode", "mode": "move"}) == []
    dropped = box.put(3, {"type": "power", "action": "stop"})
    assert [(p, m["type"]) for p, m, _ in dropped] == [(1, "power"), (1, "mode")]  # Enable after Stop: never
    assert all("Stop came after" in why for *_, why in dropped)
    got = [box.get()[1] for _ in range(box.qsize())]
    assert [m["type"] for m in got] == ["power", "sim", "ranges"] and got[0]["action"] == "stop"  # the rest in turn
    assert box.empty()


def test_a_pages_stream_targets_coalesce_and_a_flood_is_bounded():
    box = Inbox(POLICY)
    for x in range(100):  # a slider behind a busy thread: one target, its latest
        box.put(1, {"type": "stream", "target": [x, 0, 0, 0, 0, 0]})
    box.put(2, {"type": "stream", "target": [7, 0, 0, 0, 0, 0]})  # another page's own
    assert box.qsize() == 2 and box.get()[1]["target"][0] == 99
    for x in range(CAP - 1):
        assert box.put(1, {"type": "sim", "action": "drop", "n": x}) == []
    ((p, m, why),) = box.put(1, {"type": "sim", "action": "drop", "n": "last"})  # full: dropped, said
    assert p == 1 and m["n"] == "last" and "behind" in why and box.qsize() == CAP
    moot = box.put(1, {"type": "power", "action": "stop"})  # never dropped: first, page 2's target moot
    assert [(p, m["type"]) for p, m, _ in moot] == [(2, "stream")] and box.get()[1]["action"] == "stop"
    assert verbs.refusal(m, why, 1, "emu") == {
        "type": "refused",
        "to": 1,
        "re": "sim",
        "action": "drop",
        "message": why,
        "widget": "pitcher.drop",
    }


def test_a_message_that_is_not_a_command_is_refused_not_taken_apart():
    out = []
    live = live_stub(_out=out.append, lease=None)
    for msg in ([1, 2], {"type": ["power"]}, {"type": "power", "action": {"stop": 1}}, {"action": "stop"}, "stop"):
        assert not admission.admit_common(
            verbs, live, msg, 7, "emu", POLICY
        )  # a list type once raised TypeError on the loop, dropping the page
        t = msg.get("type") if isinstance(msg, dict) else None
        assert (
            out[-1]["type"] == "refused" and out[-1]["to"] == 7 and out[-1]["re"] == (t if isinstance(t, str) else None)
        )
