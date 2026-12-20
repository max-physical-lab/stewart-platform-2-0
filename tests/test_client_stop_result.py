"""A client's Stop is answered by its own board outcome, never an earlier frame or another request."""

import asyncio
import json
import threading
from types import SimpleNamespace
from typing import cast

from host.base.refused import Refused
from host.client.api import Client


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
