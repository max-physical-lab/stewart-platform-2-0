"""Snapshot.take says whether a picture is asked for, and refuses another within EVERY_S (the picture is taken by a thread of its own)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from host.base import stallctx


def test_take_asks_for_a_picture_then_refuses_within_every_s(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    asked: list[str] = []
    monkeypatch.setattr(stallctx, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(stallctx, "start_picture", lambda run, why: asked.append(why))
    snap = stallctx.Snapshot(report=lambda **_fields: None)

    assert snap.take("first") is True
    clock[0] += stallctx.EVERY_S - 1
    assert snap.take("too soon") is False
    clock[0] += 1
    assert snap.take("due") is True
    assert asked == ["first", "due"]
