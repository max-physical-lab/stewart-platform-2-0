"""The frame envelope (host/session/hostframe.py envelope)."""

from __future__ import annotations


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
