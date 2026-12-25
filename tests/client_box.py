"""The client tests' shared pieces: the fake Client, the command's end as a program reads it. Used by tests/test_client_hub.py and tests/test_client_runs.py."""

import json

import pytest

from host.client import cli


class Fake:
    """host.client.api.Client's surface the CLI uses; records what is sent."""

    made: list = []
    machine = "emu"
    rig = "platform"
    job = None  # (no Move planned)

    def __init__(self, url, timeout=30.0, who=None):
        self.url, self.who, self.sent, self.claims, self.you = url, who, [], 0, 3
        Fake.made.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def hello(self):
        return {"machine": Fake.machine, "build": "0123456789abcdef", "rig": Fake.rig}

    def claim(self, timeout=5.0):
        self.claims += 1

    def power(self, action, timeout=5.0, **fields):
        self.sent.append({"type": "power", "action": action, **fields})

    def stop_script(self):
        self.sent.append({"type": "stopScript"})

    def frame(self, fresh=False, timeout=5.0):
        return {
            "t": 1.0,
            "driver": self.you,
            "lease": {},
            "host": {
                "mode": "idle",
                "pose": [0.0] * 6,
                "power": {"state": "off", "drives": ["off"] * 6, "fault": None, "next": ["power enable"]},
            },
        }

    def command(self, msg, until=None, timeout=5.0):
        self.sent.append(msg)

    def preview(self, msg, timeout=5.0):
        self.sent.append(msg)
        return {"arc": [[0.0, 1.0, 2.0, 3.0]]}

    def ask(self, msg, timeout=10.0):
        self.sent.append(msg)
        return {"asked": msg["type"]}


def install(monkeypatch) -> type[Fake]:
    """Fake in place of the CLI's Client."""
    Fake.made, Fake.machine = [], "emu"
    monkeypatch.setattr(cli, "Client", Fake)
    return Fake


def refused(capsys, argv: list[str]) -> str:
    """The command's end as a program reads it: exit code 2 (refused) and one failed document on stdout; -> its message."""
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    assert e.value.code == 2
    doc = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert doc["ok"] is False and doc["error"]["code"] == "refused"
    return doc["error"]["message"]


def ended_with(capsys, argv: list[str], code: int) -> dict:
    """A command's end: the exit code and, last on stdout, the one document (#640)."""
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    assert e.value.code == code
    return json.loads(capsys.readouterr().out.splitlines()[-1])


class Runner:
    """A client of a hub that runs a routine for two frames and writes its recording after the script has ended (the file's export is later than the run)."""

    def __init__(self, recording):
        host = {"recording": recording, "power": {"state": "on", "fault": ""}}
        at = [{"host": {**host, "script": script}} for script in ({"elapsed": 0.0}, {"elapsed": 1.0}, None)]
        self.cur, self.frames = at[0], iter(at[1:])
        self.waited = []
        self.let = None  # what had been waited for when the lease was let go

    def command(self, msg, until=None, timeout=5.0, stir=False):
        assert stir, "a start that is still being certified is not given up on"

    def let_go(self):
        self.let = list(self.waited)

    def frame(self, fresh=False, timeout=5.0):
        self.cur = next(self.frames, self.cur)
        return self.cur

    def wait_for(self, pred, timeout=20.0):
        return pred(self.cur)

    def wait_recorded(self, name, timeout=60.0):
        self.waited.append(name)
        return {"name": name, "samples": 7}
