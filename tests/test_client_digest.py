"""host/client/digest.py and host/client/envelope.py: what an agent reads at the end of every command (one document, one digest, an exit code that says how it ended)."""

import json

import pytest

from host.client import cli, envelope
from host.client.api import Client
from host.client.digest import digest


def _frame(**host) -> dict:
    power = {
        "state": "fault",
        "drives": ["off", "off", "on", "off", "off", "off"],
        "fault": "leg 2: disabled (0x3A = 0) while on",
        "held": None,
        "next": ["power release", "power enable (once off)"],
    }
    h = {
        "mode": "idle",
        "pose": [0.0001234, 0, 135.0, 0, 0, 0],
        "lost": None,
        "unreachable": False,
        "cancelled": None,
        "move": None,
        "script": None,
        "stream": None,
        "limit": None,
        "recording": None,
        "power": power,
    }
    return {"t": 12.34567, "driver": None, "lease": {"holder": None, "who": None, "ttl": None}, "host": {**h, **host}}


def test_a_digest_says_what_is_wrong_and_the_way_back():
    d = digest(_frame())
    assert d["power"] == "fault" and d["fault"].startswith("leg 2") and d["next"] == ["power release", "power enable (once off)"]
    assert d["drives"][2] == "on" and d["pose"][0] == 0.0 and d["t"] == 12.346
    assert not {"move", "script", "lost", "held", "cancelled"} & d.keys()  # (a quiet machine is a short line)


def test_a_digest_carries_what_is_under_way_and_why_it_cannot_drive():
    d = digest(_frame(move={"progress": 0.5, "T": 2.0}, lost="no encoder reads yet from legs [1]", cancelled="a Stop", unreachable=True))
    assert d["move"] == {"progress": 0.5, "T": 2.0} and d["lost"].startswith("no encoder reads") and d["cancelled"] == "a Stop" and d["unreachable"] is True


def test_the_documents_and_their_exit_codes(capsys):
    envelope.emit(envelope.success("status", None, {"power": "off"}))
    assert json.loads(capsys.readouterr().out) == {"ok": True, "verb": "status", "state": {"power": "off"}}
    for code, rc in (("refused", 2), ("timeout", 3), ("connection", 4), ("failed", 1), ("usage", 64)):
        with pytest.raises(SystemExit) as e:
            envelope.emit(envelope.failure("x", code, "why", None, cause=None))
        doc = json.loads(capsys.readouterr().out)
        assert e.value.code == rc and doc["error"] == {"code": code, "message": "why"}


def test_a_usage_error_is_a_document_not_a_traceback(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["run", "--traj", "/nonexistent/traj.json"])
    doc = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert e.value.code == envelope.USAGE and doc["error"]["code"] == "usage" and "/nonexistent/traj.json" in doc["error"]["message"]


class _Moved:
    """A client whose host reports a move that ends 3 mm short of its target (a stop, a fault): the outcome says so and why."""

    def __init__(self, pose, fault=None):
        self.f = {
            "t": 5.0,
            "host": {"move": None, "pose": pose, "lost": None, "cancelled": None, "power": {"state": "fault" if fault else "on", "fault": fault}},
        }

    def frame(self, fresh=False, timeout=5.0):
        return self.f

    def wait_for(self, pred, timeout=20.0):
        return pred(self.f) or True

    finish_move = Client.finish_move
    _arrival = Client._arrival


def test_a_move_that_stops_short_says_so_and_why():
    done = _Moved([0, 0, 10.0, 0, 0, 0]).finish_move({"T": 1.0}, [0, 0, 10, 0, 0, 0])
    assert done["outcome"] == "done" and done["error"] == {"mm": 0.0, "deg": 0.0}
    short = _Moved([0, 0, 7.0, 0, 0, 0], fault="stall trip (0x9D)").finish_move({"T": 1.0}, [0, 0, 10, 0, 0, 0])
    assert short["outcome"] == "short" and short["error"]["mm"] == 3.0 and short["why"] == "stall trip (0x9D)"
