"""One hello and one frame envelope (host/session/hostframe.py hello_of, envelope): the served session's (host/served/realframe.py)
builds them only there, and the page reads `q` at `base.pose`, never the host's `joints`/`drawn` keys
(removed in refactor C: they were the real host's own copy of q and base.pose)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _text(rel: str) -> str:
    return (ROOT / rel).read_text()


def test_only_hostframe_calls_the_wire_builders():
    for rel in ("host/served/realframe.py",):
        assert "wire.hello(" not in _text(rel), f"{rel} builds hello itself: use hostframe.hello_of"
    assert "wire.hello(" in _text("host/session/hostframe.py")


def test_the_page_reads_q_and_base_pose_only():
    for rel in ("web/control/page.js",):
        src = _text(rel)
        assert not re.search(r"host\.(joints|drawn)\b", src), f"{rel} reads a removed host key"
        assert "f.base.pose" in src and "byLeg(f.q" in src


def test_the_envelope_is_the_one_frame_shape():
    from host.session import hostframe

    env = hostframe.envelope(
        t=1.0,
        w=2.0,
        q=[0.0] * 36,
        pose=[0.0] * 6,
        mode="idle",
        paused=False,
        k=1.0,
        rt=1.0,
        driver=None,
        lease=None,
        power_can={},
        machine=None,
        board=None,
        host={},
        sim={"x": 1},
    )
    assert set(env) == {
        "type",
        "t",
        "w",
        "q",
        "base",
        "mode",
        "paused",
        "k",
        "rt",
        "driver",
        "lease",
        "power_can",
        "machine",
        "board",
        "host",
        "sim",
    }
    assert env["type"] == "frame" and env["base"] == {"pose": [0.0] * 6}
