"""The check after a repair of a leg (#1660) on the emulated machine: a sound one passes; one leg made to slide, or soft, is named; the camera's part by a stand-in."""

import asyncio
import importlib.util
import os
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from tests.realws import emu_server, run

spec = importlib.util.spec_from_file_location("legcheck", "probe/real-legcheck.py")
assert spec is not None and spec.loader is not None
legcheck = importlib.util.module_from_spec(spec)
spec.loader.exec_module(legcheck)


def test_a_sound_machine_passes_and_a_loose_leg_is_named():
    secs = os.environ.get("LEGCHECK_SECS", "20")

    async def go():
        async with emu_server(booted=True, scale=1.0) as (c, hub, live):
            url = str(c.server.make_url("")).rstrip("/")

            async def check(*more):
                p = await asyncio.create_subprocess_exec(
                    sys.executable, "probe/real-legcheck.py", "--hub", url, "--secs", secs, "--no-camera", *more,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env={**os.environ, "PYTHONPATH": "."},
                )  # fmt: skip
                text = (await p.communicate())[0].decode()
                print(text, flush=True)
                return p.returncode, text.strip().splitlines()[-1], live.session.machine.status().state

            rc, last, state = await check()
            assert rc == 0 and last.startswith("PASS") and state == "on", last
            if secs != "20":  # (the length REAL runs, once)
                return
            rc, last, state = await check("--pretend", "2,0.6,1.0")
            assert rc == 1 and "leg 2 or 3 (drive 3 or 4) is loose: slide" in last and last.count("loose") == 1, last
            assert state == "off"
            rc, last, state = await check("--pretend", "3,0,1.12")
            assert rc == 1 and "leg 3 (drive 4) is loose: spring" in last and last.count("loose") == 1, last

    run(go(), 600)


def test_the_camera_says_which_of_two_legs_slid():
    J = np.array([[-0.4, 0.05], [0.4, 0.1], [0.239, -0.373], [-0.203, 0.393], [-0.4, -0.05], [-0.2, -0.4]])
    s, legs = legcheck.slide_of(J[2] * 0.6, J)
    assert legs == [2, 3] and s == pytest.approx(0.6, rel=0.1)
    assert legcheck.slide_of(J[2] * 0.6, J, np.array([0, 0, 0.5, 0.1, 0, 0]))[1] == [2]
    assert legcheck.slide_of(J[2] * 0.6, J, np.array([0, 0, 0.1, -0.5, 0, 0]))[1] == [3]
    assert legcheck.slide_of(J[2] * 0.6, J, np.zeros(6))[1] == [2, 3]  # (too little for the camera: both stay named)


class Eye:
    """The hub's camera as the check asks for it: a reading a measure, some of them bad."""

    def __init__(self, rows):
        self.rows, self.said = list(rows), []

    def ask(self, m, timeout=10.0):
        if m["action"] == "vision.measure":
            self.said.append({"at": len(self.said) + 1.0, **self.rows.pop(0)})
            return {}
        since = m.get("since")
        return {
            "busy": False,
            "last": self.said[-1] if self.said else None,
            "rows": [r for r in self.said if since is None or r["at"] > since],
        }


def test_the_cameras_reading_is_the_median_of_good_rows():
    good = [{"ok": True, "e_deg": [0, 0, x, 0, 0, 0]} for x in (0.1, 0.2, 9.0, 0.3, 0.2)]
    bad = {"ok": False, "why": "moved"}
    assert legcheck.camera(Eye([bad, *good]))[2] == pytest.approx(0.2)


def test_no_reading_is_said(monkeypatch):
    now = [0.0]
    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + 5.0))
    monkeypatch.setattr(legcheck, "time", clock)
    with pytest.raises(RuntimeError, match="read the cranks 0 times"):
        legcheck.camera(Eye([{"ok": False}] * 99))
