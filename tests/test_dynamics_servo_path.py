"""#215: Dynamics reads the drive fit beside the stewart.xml it is given, so a copy judged elsewhere (tools/assets-pull.sh, products-fetch)
is judged with its own servo.json, not this checkout's."""

from __future__ import annotations

import pytest

from host.rules import dynamics


class _Read(Exception):
    pass


def test_the_servo_fit_is_read_beside_the_model(tmp_path, monkeypatch):
    seen = []

    def load(path):
        seen.append(path)
        raise _Read

    monkeypatch.setattr(dynamics, "load", load)
    xml = tmp_path / "stewart.xml"
    xml.write_text("<mujoco/>", encoding="utf-8")
    with pytest.raises(_Read):
        dynamics.Dynamics({}, xml)
    assert seen == [tmp_path / "servo.json"]
