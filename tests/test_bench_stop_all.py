"""The bench's Stop brakes every drive even when one cannot be reached, and the four bench CLIs brake on the way out
when a run raises. Fakes only: no serial port."""

import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from bench import lab_settings, limits, multi_tune, suite, tune
from bench.jog import Rig

ROOT = Path(__file__).resolve().parent.parent


def test_one_failing_drive_does_not_stop_braking_others(monkeypatch):
    rig = Rig("", 16.0)  # no port: an offline bridge, nothing opened
    rig.servos = {1: "s1", 2: "s2", 3: "s3"}  # pyright: ignore[reportAttributeAccessIssue]
    braked = []

    def brake(s):
        braked.append(s)
        if s == "s2":
            raise OSError("drive 2 gone")

    monkeypatch.setattr(rig, "brake", brake)
    msg = rig.stop_all()
    assert braked == ["s1", "s2", "s3"]
    assert msg.startswith("stop sent to 2/3; failed:") and "drive 2 gone" in msg
    assert rig.lab.snapshot()["state"] == "fault" and not any(rig.synced.values())


class FakeRig:
    def __init__(self, *_):
        self.br = SimpleNamespace(error=None, bus_states=lambda: [])
        self.servos, self.read_hz, self.stops = {4: None, 5: None, 6: None}, 0.0, 0

    def scan(self):
        return "scanned"

    def stop_all(self):
        self.stops += 1
        return "stop sent"


def boom(*_a, **_k):
    raise RuntimeError("mid-run")


# tool, the work it does once the rig is up (raises mid-run), argv
TOOLS = [(suite, "run_one", ["--only", "x"]), (tune, "one", ["g", "out"]), (multi_tune, "run", ["g", "out"]),
         (limits, "test_bus", ["--port", "fake", "--only", "bus"])]


@pytest.mark.parametrize(("mod", "work", "argv"), TOOLS, ids=[t[0].__name__ for t in TOOLS])
def test_cli_main_stops_on_exception(monkeypatch, tmp_path, mod, work, argv):
    rigs = []
    monkeypatch.setattr(mod, "Rig", lambda *a: rigs.append(FakeRig(*a)) or rigs[-1])
    monkeypatch.setattr(mod, work, boom)
    monkeypatch.setattr(sys, "argv", [mod.__name__, *argv])
    if mod is suite:
        monkeypatch.setattr(suite, "ROOT", tmp_path)
        monkeypatch.setattr(suite, "plan", lambda only: [("x", {}, 500, 0)])
    if mod in (tune, multi_tune):
        monkeypatch.setattr(mod, "grid", lambda g: [("t", {}, {})] if mod is tune else [("t", {})])
    with pytest.raises(RuntimeError, match="mid-run"):
        mod.main()
    assert rigs and rigs[0].stops == 1


def test_motor_html_read_hz_matches_settings():
    m = re.search(r"位置讀取 (\d+) Hz", (ROOT / "bench" / "motor.html").read_text())
    assert m and float(m.group(1)) == lab_settings.LAB_READ_HZ
