"""The certify worker is one per motion space for the whole process (host/safety/certify.py worker): two threads asking for the same space at
once (the warm-up thread and a command) get the one worker, never two child processes of which one would be lost."""

from __future__ import annotations

import threading
import time

from host.safety import certify


class _Builds:
    def __init__(self):
        self.made: list[str] = []
        self.closed: list[str] = []

    def factory(self):
        builds = self

        class FakeWorker:
            def __init__(self, factory, signature, qos=None):
                time.sleep(0.05)  # (the real child starts in this time: the race is between the check and the entry)
                builds.made.append(signature)
                self.signature = signature

            def close(self):
                builds.closed.append(self.signature)
        return FakeWorker


def test_threads_asking_for_one_space_at_once_share_one_worker(monkeypatch):
    builds = _Builds()
    monkeypatch.setattr(certify, "Worker", builds.factory())
    monkeypatch.setattr(certify, "_workers", {})
    barrier, got = threading.Barrier(8), []

    def ask():
        barrier.wait()
        got.append(certify.worker("space-a"))
    threads = [threading.Thread(target=ask) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert builds.made == ["space-a"], f"one child for one space, got {builds.made}"
    assert len(got) == 8 and all(w is got[0] for w in got)
    assert builds.closed == []


def test_a_new_space_closes_the_old_worker_once(monkeypatch):
    builds = _Builds()
    monkeypatch.setattr(certify, "Worker", builds.factory())
    monkeypatch.setattr(certify, "_workers", {})
    a = certify.worker("space-a")
    b = certify.worker("space-b")
    assert a is not b and builds.closed == ["space-a"] and list(certify._workers) == ["space-b"]
