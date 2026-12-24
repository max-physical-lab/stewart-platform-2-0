"""A fatal session ends `host.server --machine emu` with exit code 75 (EX_TEMPFAIL, launchd's restart) after the
drives were told stop (the event log's `closed`), and a watching page hears `{"type": "fatal", "why"}` before the process goes.
The fatal is a real one of the session's own (frames that fail FRAME_FAILS in a row: `realframe.frame` made to raise in the child);
the server is a real subprocess on a free port, nothing but the emulator's pty is opened."""

import asyncio
import json
import os
import subprocess
import sys
import time

import pytest
from aiohttp import ClientSession, WSMsgType

from hwc.serve.lifecycle import FATAL_CODE
from tests.emufix import SCALE
from tests.rtstub import sp2_daemon_binary
from tests.test_real_signals import ROOT, _port

pytestmark = (
    pytest.mark.slow
)  # 997 s in CI run 46650451303 (the file's one test): the push gate's -m 'not slow' leaves it out
WATCH_S = 180  # s: the whole wait for the fatal, connection retries included

CHILD = """import sys
from host.served import realframe
from host import server
def boom(live):
    raise RuntimeError("frame broken on purpose (tests/test_real_fatal_exit.py)")
realframe.frame = boom
sys.argv = ["host.server", *sys.argv[1:]]
server.main()
"""


async def _watch(port: int, proc) -> list[dict]:
    """A page's messages from its hello to the `fatal` (the connection is retried until the session is built). AssertionError when no
    fatal comes within WATCH_S in all: the retries and every read count against that one deadline."""
    end = time.monotonic() + WATCH_S
    async with ClientSession() as c:
        while time.monotonic() < end:
            assert proc.poll() is None, "the server exited before it was up"
            try:
                async with c.ws_connect(f"http://127.0.0.1:{port}/ws") as ws:
                    got: list[dict] = []
                    while True:
                        m = await asyncio.wait_for(ws.receive(), max(0.0, end - time.monotonic()))
                        if m.type != WSMsgType.TEXT:  # closed by the hub (the fatal error closes every page's socket)
                            break
                        got.append(json.loads(m.data))
                    if any(x["type"] == "fatal" for x in got):
                        return got
            except (OSError, asyncio.TimeoutError, TypeError, ValueError):
                pass
            await asyncio.sleep(min(0.5, max(0.0, end - time.monotonic())))
    raise AssertionError(f"no fatal within {WATCH_S} s")


def test_a_fatal_session_tells_the_pages_and_exits_75(tmp_path):
    log, port = tmp_path / "link.jsonl", _port()
    proc = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(port), "--machine", "emu", "--scale", str(SCALE), "--log", str(log)],
        cwd=ROOT,
        env={**os.environ, "SP2_DAEMON_BIN": str(sp2_daemon_binary())},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        got = asyncio.run(_watch(port, proc))
        code = proc.wait(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
    kinds = [m["type"] for m in got]
    fatal = next(m for m in got if m["type"] == "fatal")
    assert kinds[0] == "hello" and "frame broken on purpose" in fatal["why"], kinds
    assert any(m.get("fatal") for m in got if m["type"] == "error"), (
        kinds
    )  # (the old fatal error is still sent to older pages)
    assert code == FATAL_CODE, code
    events = [json.loads(line)["kind"] for line in log.read_text().splitlines()]
    assert events.count("closed") == 1, events[-5:]  # the drives were told stop before the exit
