"""A client's Stop is answered by its own board outcome, never an earlier frame or another request."""

import asyncio
import json
import threading
from types import SimpleNamespace
from typing import cast

import pytest

from host.base.refused import Refused
from host.client.api import Client
from host.client.cli import failure_doc


class OfflineClient(Client):
    def connect_test_sender(self, sent):
        async def send(text):
            sent.append(json.loads(text))

        self._ws = SimpleNamespace(send_str=send)

    def _call(self, coro, timeout=5.0):
        return asyncio.run(coro)


def test_old_stopped_frame_and_another_stops_refusal_cannot_answer_this_stop():
    client = cast(OfflineClient, OfflineClient.offline())
    client.hear({"type": "frame", "host": {"power": {"state": "stopped"}}})
    sent, done, errors = [], threading.Event(), []
    client.connect_test_sender(sent)

    def request():
        try:
            client.power("stop", timeout=3.0)
        except Exception as exc:  # record the actual response from this request
            errors.append(exc)
        finally:
            done.set()

    thread = threading.Thread(target=request)
    thread.start()
    try:
        for _ in range(100):
            if sent:
                break
            threading.Event().wait(0.01)
        assert sent and sent[0]["id"] == "cli-1" and sent[0]["ask"] == 1
        assert not done.wait(0.05), "an old stopped frame answered a new Stop"
        client.hear({"type": "refused", "re": "power", "action": "stop", "ask": 2, "message": "other stop"})
        assert not done.wait(0.05), "another Stop's refusal answered this one"
        client.hear({"type": "refused", "re": "power", "action": "stop", "ask": 1, "message": "board refused"})
        assert done.wait(2)
        assert len(errors) == 1 and isinstance(errors[0], Refused) and "board refused" in str(errors[0])
    finally:
        thread.join(4)
    assert not thread.is_alive()


def test_only_this_stops_success_reply_completes_it():
    client = cast(OfflineClient, OfflineClient.offline())
    client.hear({"type": "frame", "host": {"power": {"state": "stopped"}}})
    sent, done, errors = [], threading.Event(), []
    client.connect_test_sender(sent)

    def request():
        try:
            client.power("stop", timeout=3.0)
        except Exception as exc:
            errors.append(exc)
        finally:
            done.set()

    thread = threading.Thread(target=request)
    thread.start()
    try:
        for _ in range(100):
            if sent:
                break
            threading.Event().wait(0.01)
        assert sent and sent[0]["id"] == "cli-1"
        client.hear({"type": "power", "action": "stop", "id": "cli-2", "ok": True, "data": {}})
        assert not done.wait(0.05), "another Stop's success answered this one"
        client.hear({"type": "power", "action": "stop", "id": "cli-1", "ok": True, "data": {}})
        assert done.wait(2)
        assert errors == []
    finally:
        thread.join(4)
    assert not thread.is_alive()


def test_a_refused_moves_job_reaches_the_script_and_the_command_lines_document():
    """The hub's refusal names the job it had given the Move: `job <id>` looks it up, so the client may not drop it."""
    client = cast(OfflineClient, OfflineClient.offline())
    client.connect_test_sender([])
    answer = threading.Timer(
        0.1, lambda: client.hear({"type": "refused", "re": "move", "message": "not run: a Stop came", "job": "b-7"})
    )
    answer.start()
    with pytest.raises(Refused, match="a Stop came") as e:
        client.move([0, 0, 1, 0, 0, 0], timeout=5.0)
    assert e.value.job == "b-7"
    assert failure_doc("move", e.value, None)["error"]["job"] == "b-7"
    assert "job" not in failure_doc("move", Refused("no lease", re="move"), None)["error"]
