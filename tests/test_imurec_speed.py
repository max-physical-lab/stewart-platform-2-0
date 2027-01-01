"""An IMU campaign's positioning speed is validated before it connects."""

import json
import sys
from unittest.mock import MagicMock

import numpy as np
import pytest

from host.analysis import imurec, recdrive
from host.base.refused import SETPOINT_MOVED
from hwc.serve.refused import Refused
from host.client import api


@pytest.mark.parametrize("speed", ["0", "-0.1", "1.01", "nan", "inf", "bad"])
def test_invalid_speed_is_rejected_before_connecting(speed, monkeypatch, capsys):
    client = MagicMock()
    monkeypatch.setattr(api, "Client", client)
    monkeypatch.setattr(sys, "argv", ["imurec", "level", "--speed", speed])
    with pytest.raises(SystemExit) as exc:
        imurec.main()
    assert exc.value.code == 2
    assert "speed must be a number" in capsys.readouterr().err
    client.assert_not_called()


@pytest.mark.parametrize(
    "argument,expected,legacy_speed",
    [([], 0.5, 0.5), (["--speed", "0.05"], 0.05, 0.5), ([], 0.1, 0.1), (["--speed", "0.05"], 0.05, 0.1)],
)
def test_level_invocation_uses_speed_for_each_position_and_home_return(
    argument, expected, legacy_speed, tmp_path, monkeypatch
):
    client = MagicMock()
    client.frame.return_value = {"host": {"power": {"state": "on"}}}
    client.finish_move.return_value = {"outcome": "done"}
    monkeypatch.setattr(api, "Client", MagicMock(return_value=client))
    monkeypatch.setattr(imurec, "home_pose", lambda: np.zeros(6))
    monkeypatch.setattr(recdrive, "SPEED", legacy_speed)
    monkeypatch.setattr(imurec.paths, "imu_dir", lambda name: tmp_path / name)
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(imurec, "store", lambda: MagicMock(read=lambda: {}))
    monkeypatch.setattr(imurec, "esp", lambda *args: [])
    monkeypatch.setattr(imurec.time, "sleep", lambda _: None)
    monkeypatch.setattr(imurec, "read_still", lambda _: {"q": [0.0] * 6})
    tap = MagicMock()
    tap.__enter__.return_value = tap
    tap.n, tap.err = 0, None
    monkeypatch.setattr(imurec, "Tap", lambda *args: tap)
    monkeypatch.setattr(imurec, "store_level", lambda *args: 0)
    monkeypatch.setattr(sys, "argv", ["imurec", "level", "speed-test", *argument])
    with pytest.raises(SystemExit) as exc:
        imurec.main()
    assert exc.value.code == 0
    assert client.move.call_count == len(imurec.level_rows()) + 2
    assert all(call.args[1] == expected for call in client.move.call_args_list)
    assert all(call.args[0] == [0.0] * 6 for call in client.move.call_args_list[-2:])
    assert json.loads((tmp_path / "speed-test" / "header.json").read_text())["speed"] == expected


def test_retry_keeps_the_requested_speed(monkeypatch):
    client = MagicMock()
    client.move.side_effect = [Refused("not run: the machine moved", code=SETPOINT_MOVED), {"T": 1}]
    client.finish_move.return_value = {"outcome": "done"}
    monkeypatch.setattr(recdrive.time, "sleep", lambda _: None)
    recdrive.go(client, [0.0] * 6, 0.05)
    assert client.move.call_count == 2
    assert all(call.args[1] == 0.05 for call in client.move.call_args_list)
