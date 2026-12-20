"""Video recording through the hub's camd command contract."""

from contextlib import contextmanager
import json
import time
import urllib.request

from core import paths


def status():
    with urllib.request.urlopen(paths.url("camd") + "/status", timeout=10) as response:
        return json.load(response)


def command(client, msg, predicate):
    client.command(msg)
    deadline = time.monotonic() + 10
    while not predicate(status()):
        if time.monotonic() >= deadline:
            raise TimeoutError(f"camd {msg['action']} did not take effect")
        time.sleep(0.1)


@contextmanager
def video(client, name, seconds, profile=None):
    initial = status()
    before = initial["profile"]
    if initial["video"] is not None:
        raise RuntimeError("camd already has an active video")
    if profile is not None and before != profile and initial["subscribers"]:
        raise RuntimeError(f"camd is at the {before} profile with a subscriber: not switched under it")
    switched = profile is not None and before != profile
    attempted = False
    try:
        if switched:
            command(client, {"type": "camd", "action": "profile", "name": profile}, lambda s: s["profile"] == profile)
            time.sleep(3.0)  # The source needs time to reopen before video starts.
        attempted = True
        command(
            client,
            {"type": "camd", "action": "record", "name": name, "mode": "video", "seconds": seconds},
            lambda s: (s["video"] or {}).get("name") == name,
        )
        yield
    finally:
        current = status()
        if attempted and (current["video"] or {}).get("name") == name:
            command(client, {"type": "camd", "action": "stop", "mode": "video"}, lambda s: s["video"] is None)
            current = status()
        if switched and current["profile"] != before and current["video"] is None and current["recording"] is None:
            command(client, {"type": "camd", "action": "profile", "name": before}, lambda s: s["profile"] == before)
