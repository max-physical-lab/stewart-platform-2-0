"""The experiment of #341 on the emulated machine: a drive deaf to F5 from one Enable on, well again after the recovery Enable."""

import asyncio
import os
import sys

from tests.realws import emu_server, run


def test_a_deaf_drive_is_found_recovered_from_and_the_count_goes_on():
    async def go():
        async with emu_server(booted=True, scale=0.25) as (c, hub, live):
            p = await asyncio.create_subprocess_exec(
                sys.executable, "probe/real-legstick.py", "5", str(c.server.make_url("")).rstrip("/"),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env={**os.environ, "PYTHONPATH": "."},
            )  # fmt: skip
            s = live.session
            offs, last, deaf = 0, None, False
            said = asyncio.create_task(p.stdout.read())
            while p.returncode is None:
                st = s.machine.status()
                if st.state != last:
                    print("state", st.state, str(st.fault)[:160], flush=True)
                    if st.state == "off":
                        offs += 1
                        if offs == 3:
                            s.emulator.command("fault 2 frozen_f5")
                            deaf = True
                    if st.state == "enabling" and last == "fault" and deaf:
                        s.emulator.command("fault 2 frozen_f5 off")
                        deaf = False
                    last = st.state
                await asyncio.sleep(0.005)
            text = (await said).decode()
            print(text)
            assert p.returncode == 0 and "5 Enables" in text and "1 left a leg that sticks, 1 of them faulted" in text, text
            assert text.count("    Enable ") == 1 and "leg 2 " in text and "FOLLOWS after it alone was enabled again" in text, text

    run(go(), 400)
