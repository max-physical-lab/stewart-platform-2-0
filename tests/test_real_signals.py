"""SIGHUP and SIGTERM end `host.server --machine emu` through the session's close(stop=True): the link is closed (the event log's
`closed`), the emulator child goes with it, and the process exits. The server is a real subprocess on a free port; nothing but the
emulator's pty is opened."""

import asyncio
import json
import signal
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from aiohttp import ClientConnectorError, ClientSession, WSMsgType

ROOT = Path(__file__).resolve().parents[1]


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _built(port: int, proc) -> None:
    """The first page's hello: the session is built and served. Only "not listening yet" is waited out; any other answer (a
    session that failed to build closes the page) fails at once with what the server said, not after 600 rebuilds."""
    async with ClientSession() as c:
        for _ in range(600):
            assert proc.poll() is None, "the server exited before it was up"
            try:
                ws = await c.ws_connect(f"http://127.0.0.1:{port}/ws")
            except ClientConnectorError:
                await asyncio.sleep(0.5)
                continue
            async with ws:
                msg = await asyncio.wait_for(ws.receive(), 180)
                assert msg.type == WSMsgType.TEXT, f"the server answered the first page with {msg.type.name} {msg.data} {msg.extra}"
                got = json.loads(msg.data)
                assert got["type"] == "hello", f"the first message was not a hello: {got}"
                return
    raise AssertionError("the server never listened")


@pytest.mark.parametrize("sig", [signal.SIGHUP, signal.SIGTERM])
def test_a_signal_closes_the_link_and_the_server_exits(sig, tmp_path):
    log, port = tmp_path / "link.jsonl", _port()
    proc = subprocess.Popen([sys.executable, "-m", "host.server", str(port), "--machine", "emu", "--scale", "0.25", "--log", str(log)],
                            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        asyncio.run(_built(port, proc))
        proc.send_signal(sig)
        proc.wait(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
    kinds = [json.loads(line)["kind"] for line in log.read_text().splitlines()]
    assert "closed" in kinds, kinds[-5:]
    assert kinds.count("closed") == 1
