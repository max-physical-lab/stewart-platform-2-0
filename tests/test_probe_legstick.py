"""The experiment of #341 on the emulated machine: a drive deaf to F5 from one Enable on, well again after the recovery Enable, or by itself before the board
calls it a fault. On a firmware with the check stroke the experiment refuses to count (seen on enable-proof: `enabling` 1.55 s)."""

import asyncio
import os
import sys

import numpy as np
import pytest

from tests.realws import emu_server, run



async def _experiment(live, c, n: int, watch=lambda st, last: None) -> tuple[int, str]:
    p = await asyncio.create_subprocess_exec(
        sys.executable, "probe/real-legstick.py", str(n), str(c.server.make_url("")).rstrip("/"),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env={**os.environ, "PYTHONPATH": "."},
    )  # fmt: skip
    last = None
    said = asyncio.create_task(p.stdout.read())
    while p.returncode is None:
        st = live.session.machine.status()
        if st.state != last:
            print("state", st.state, str(st.fault)[:160], flush=True)
        watch(st, last)
        last = st.state
        await asyncio.sleep(0.005)
    text = (await said).decode()
    print(text)
    return p.returncode, text


@pytest.mark.parametrize("ends", ["fault", "free"])
def test_a_deaf_drive_is_found_and_the_count_goes_on(ends):
    async def go():
        async with emu_server(booted=True, scale=0.25) as (c, hub, live):
            s, n = live.session, {"off": 0, "deaf": False, "from": None, "far": 0.0}

            def watch(st, last):
                if st.state == "off" and last != "off":
                    n["off"] += 1
                    if n["off"] == 3:
                        s.emulator.command("fault 2 frozen_f5")
                        n["deaf"] = True
                if st.state != "on":
                    n["from"] = None
                elif n["from"] is None:
                    n["from"] = s.host.q[2]
                gone = 0.0 if n["from"] is None else abs(np.degrees(s.host.q[2] - n["from"]))  # (deg: how far the target has gone since `on`; the drive stands)
                n["far"] = max(n["far"], gone)
                if n["deaf"] and (st.state == "enabling" and last == "fault" if ends == "fault" else gone > 0.6):
                    s.emulator.command("fault 2 frozen_f5 off")
                    n["deaf"] = False

            rc, text = await _experiment(live, c, 5, watch)
            print("the target went", n["far"], "still deaf", n["deaf"])
            assert rc == 0 and "5 Enables" in text and text.count("    Enable ") == 1 and "leg 2 " in text, text
            assert "when all six followed" in text
            if ends == "fault":
                assert "1 left a leg that sticks, 1 of them faulted" in text and "FOLLOWS after it alone was enabled again" in text, text
                assert "ENABLED AGAIN ALONE: 1 legs that stuck, 1 of them then followed: no answer yet" in text, text
            else:
                assert "1 left a leg that sticks, 0 of them faulted" in text and "came free by itself" in text, text
                assert "it followed after the next Enable of all six" in text, text
                assert "ENABLED AGAIN ALONE: 0 legs that stuck, 0 of them then followed: no answer yet" in text, text

    run(go(), 400)
