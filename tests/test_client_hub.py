"""host.client's command line (host/client/cli.py): where it connects, what it claims, and that it never commands the real machine
unless the command line says so. A fake Client: no server."""

import pytest

from host.client import cli


class Fake:
    """host.client.api.Client's surface the CLI uses; records what is sent."""

    made: list = []
    machine = "emu"

    def __init__(self, url, timeout=30.0, who=None):
        self.url, self.who, self.sent, self.claims, self.you = url, who, [], 0, 3
        Fake.made.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def hello(self):
        return {"machine": Fake.machine, "build": "0123456789abcdef", "rig": "platform"}

    def claim(self, timeout=5.0):
        self.claims += 1

    def power(self, action, timeout=5.0, **fields):
        self.sent.append({"type": "power", "action": action, **fields})

    def stop_script(self):
        self.sent.append({"type": "stopScript"})

    def command(self, msg, until=None, timeout=5.0):
        self.sent.append(msg)

    def ask(self, msg, timeout=10.0):
        self.sent.append(msg)
        return {"asked": msg["type"]}


@pytest.fixture
def fake(monkeypatch):
    Fake.made, Fake.machine = [], "emu"
    monkeypatch.setattr(cli, "Client", Fake)
    return Fake


def test_client_never_defaults_to_real(fake, monkeypatch, capsys):
    monkeypatch.setenv("SP2_HUB", "real")  # not a default: only --hub says where
    cli.main(["power", "enable"])
    assert fake.made[-1].url == cli.hub_url("dev") == "http://127.0.0.1:8710"
    fake.machine = "real:/dev/ttyACM0"  # a dev port that turns out to be the real machine
    with pytest.raises(SystemExit, match="--hub real"):
        cli.main(["power", "enable"])
    assert fake.made[-1].sent == [] and fake.made[-1].claims == 0
    with pytest.raises(SystemExit, match="--hub real"):
        cli.main(["--hub", "http://127.0.0.1:8731", "mode", "idle"])
    cli.main(["--hub", "real", "power", "stop"])  # Stop: free, every page's
    cli.main(["power", "stop"])  # free verbs need no literal --hub real either
    cli.main(["--hub", "real", "power", "enable"])
    assert fake.made[-1].sent == [{"type": "power", "action": "enable"}] and fake.made[-1].claims == 1
    assert "[REAL /dev/ttyACM0 rig=platform sha=0123456789ab]" in capsys.readouterr().err


def test_stop_and_stop_script_never_claim(fake):
    cli.main(["power", "stop"])
    cli.main(["stop-script"])
    cli.main(["mode", "idle"])
    assert [f.claims for f in fake.made] == [0, 0, 1]
    assert [f.sent for f in fake.made] == [[{"type": "power", "action": "stop"}], [{"type": "stopScript"}], [{"type": "mode", "mode": "idle"}]]


def test_hubs_and_usage_errors(fake):
    assert cli.hub_url("emu:8799") == "http://127.0.0.1:8799" and cli.hub_url("http://h:1") == "http://h:1"
    assert cli.hub_url("sim").endswith(":8730") and cli.hub_url("real").endswith(":8731")
    with pytest.raises(SystemExit):
        cli.hub_url("felix")
    with pytest.raises(SystemExit):  # a k=v pair without `=`: argparse's usage error, not a crash
        cli.main(["run", "excite", "scale"])
    with pytest.raises(SystemExit):  # gui_only: no --force flag
        cli.main(["power", "release", "--force"])
    assert not fake.made


def test_a_value_starting_with_a_minus_reaches_its_option():
    assert cli.joined(["move", "--target", "-12,12,5,0,-8,10", "--speed", "-1"]) == ["move", "--target=-12,12,5,0,-8,10", "--speed", "-1"]
    ns = cli.parser().parse_args(cli.joined(["move", "--target", "-12,12,5,0,-8,10"]))
    assert ns.target == [-12.0, 12.0, 5.0, 0.0, -8.0, 10.0]


def test_the_rig_is_read_where_hello_carries_it():
    assert cli.rig_kind_of({"machineInfo": {"rig": "crank-level"}}) == "crank-level"
    assert cli.rig_kind_of({"rig": "platform"}) == "platform" and cli.rig_kind_of({}) == "platform"


def test_a_routine_run_needs_no_name_and_the_listings_wait_for_their_answer(fake, capsys):
    msg = cli.message(cli.parser().parse_args(["run", "--routine", "wobble", "--amp", "0.5"]))
    assert msg == {"type": "script", "routine": "wobble", "amp": 0.5}  # (the host takes `routine` alone: host/served/realcmd.py record)
    cli.main(["runs", "list"])
    cli.main(["routines", "list"])
    assert [f.sent for f in fake.made] == [[{"type": "runs", "action": "list"}], [{"type": "routines", "action": "list"}]]
    assert capsys.readouterr().out.count("asked") == 2  # (printed: asked, not fired and forgotten)
